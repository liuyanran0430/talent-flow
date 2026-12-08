"""密码哈希与校验：bcrypt（随 chroma 依赖可用），不引入新依赖。"""

import bcrypt

_ROUNDS = 10  # 内部系统取较低轮次，兼顾登录耗时与安全


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=_ROUNDS)).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), (password_hash or "").encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return False
