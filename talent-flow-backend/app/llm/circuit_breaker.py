"""LLM 全局熔断器：配额类错误触发后暂停所有 LLM 任务入队，冷却期到自动恢复。

设计定位（对照 LLM 错误码处理表）：
- 402 余额耗尽 → trip() 熔断，冷却期内 create_task 拒绝入队，避免每个任务都烧一遍失败
- 401/403 Key 无效/无权限 → 不熔断（配置错误修好即恢复），快速失败 + 高优告警
- 进程内单例 + 线程锁（后台任务在线程池执行）；内部工具无需 Redis
- 触发/恢复写 events 结构化日志，便于追溯熔断窗口
"""

import threading
import time
from datetime import datetime, timedelta

from ..core.logging_config import write_structured_event

# 余额耗尽的默认冷却时长（秒）：暂停入队 10 分钟
QUOTA_COOLDOWN_SECONDS = 10 * 60

_lock = threading.Lock()
_tripped_until: float = 0.0
_reason: str | None = None


def _log_event(action: str, reason: str, cooldown_seconds: int | None = None) -> None:
    event = {
        "event": "llm_circuit_breaker",
        "ts": datetime.now().isoformat(timespec="milliseconds"),
        "action": action,
        "reason": reason,
    }
    if cooldown_seconds is not None:
        event["cooldown_seconds"] = cooldown_seconds
        event["resume_at"] = (datetime.now() + timedelta(seconds=cooldown_seconds)).isoformat(timespec="seconds")
    write_structured_event(event)


def trip(reason: str, cooldown_seconds: int = QUOTA_COOLDOWN_SECONDS) -> bool:
    """触发熔断。已处于熔断期时不刷新恢复时间（保留最早恢复点）；返回是否本次新触发。"""
    global _tripped_until, _reason
    now = time.time()
    with _lock:
        if now < _tripped_until:
            return False
        _tripped_until = now + cooldown_seconds
        _reason = reason
    _log_event("trip", reason, cooldown_seconds)
    return True


def check() -> str | None:
    """可用返回 None；熔断中返回给用户的提示文案（含剩余等待时间）。"""
    global _reason
    now = time.time()
    with _lock:
        if now < _tripped_until:
            remaining = int(_tripped_until - now)
            minutes = remaining // 60 + 1
            return f"模型服务{_reason}，已暂停处理新任务，约 {minutes} 分钟后自动恢复"
        if _reason is not None:
            # 冷却期结束：恢复一次（避免重复记录）
            _log_event("recover", _reason)
            _reason = None
    return None


def reset_for_test() -> None:
    """仅供测试：清空熔断状态。"""
    global _tripped_until, _reason
    with _lock:
        _tripped_until = 0.0
        _reason = None
