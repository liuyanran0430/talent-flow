"""初始化账号：HR 与面试官示例账号。

用法（在 talent-flow-backend 目录下）：
    .venv\\Scripts\\python.exe scripts\\seed_users.py

默认创建：
    hr_admin / hr123456          （HR，不限部门）
    interviewer_demo / int123456 （面试官，绑定第一个部门；无部门时跳过并提示）

可带参数指定面试官归属：
    .venv\\Scripts\\python.exe scripts\\seed_users.py --int-dept 2
账号已存在时跳过（不覆盖密码）。
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.security import hash_password  # noqa: E402
from app.database import SessionLocal, init_db  # noqa: E402
from app.models import Department, User  # noqa: E402

HR_USERNAME, HR_PASSWORD, HR_NAME = "hr_admin", "hr123456", "HR 管理员"
INT_USERNAME, INT_PASSWORD, INT_NAME = "interviewer_demo", "int123456", "面试官（示例）"


def ensure_user(db, username: str, password: str, name: str, role: str, department_id: int | None) -> bool:
    if db.query(User).filter(User.username == username).first():
        print(f"跳过（已存在）：{username}")
        return False
    db.add(
        User(
            username=username,
            password_hash=hash_password(password),
            name=name,
            role=role,
            department_id=department_id,
        )
    )
    db.commit()
    print(f"已创建：{username} / {password}（{role}）")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 HR / 面试官账号")
    parser.add_argument("--int-dept", type=int, default=None, help="面试官绑定部门 id，默认取第一个部门")
    args = parser.parse_args()

    init_db()
    db = SessionLocal()
    try:
        ensure_user(db, HR_USERNAME, HR_PASSWORD, HR_NAME, "hr", None)

        dept_id = args.int_dept
        if dept_id is None:
            first_dept = db.query(Department).order_by(Department.id).first()
            dept_id = first_dept.id if first_dept else None
        if dept_id is None:
            print("提示：系统中还没有部门，面试官账号未创建；请先建部门后重新执行")
        else:
            ensure_user(db, INT_USERNAME, INT_PASSWORD, INT_NAME, "interviewer", dept_id)
    finally:
        db.close()


if __name__ == "__main__":
    main()
