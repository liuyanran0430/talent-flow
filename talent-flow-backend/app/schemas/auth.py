from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginRequest(BaseModel):
    """登录入参：用户名 + 密码。"""

    username: str = Field(..., min_length=1, max_length=64, description="用户名")
    password: str = Field(..., min_length=1, max_length=128, description="密码")

    @field_validator("username", "password")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("不能为空")
        return value


class PasswordChangeRequest(BaseModel):
    """修改密码入参。"""

    old_password: str = Field(..., min_length=1, max_length=128, description="旧密码")
    new_password: str = Field(..., min_length=6, max_length=128, description="新密码，至少 6 位")


class UserOut(BaseModel):
    """用户信息（不含密码哈希与 token）。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    name: str
    role: str
    department_id: int | None = None
