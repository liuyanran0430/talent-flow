"""简历文本 PII 脱敏：发送 LLM 前把电话/邮箱/身份证号替换为占位符，解析结果回填时还原。

设计要点：
- LLM 完成结构化（要求项判定、证据引用、基本信息提取）不需要真实 PII；
  原文中的敏感值只在 mapping 内流转，不进入模型请求与模型返回内容之外的任何存储
- 占位符带序号（[PHONE_1]/[EMAIL_1]/[ID_1]），同一值多处出现复用同一占位符，
  保证证据引用原文时还原结果一致
- 替换顺序：邮箱最前（本地部分可能含手机号样式的数字串），其次身份证（18 位，
  其子串不会误中手机号——有前后数字边界保护），再手机号，最后座机
"""

import json
import re
from typing import Any

# 手机号（含可选 +86 前缀；支持 13812345678 / 138-1234-5678 / 138 1234 5678 等 3-4-4 分组写法）
_MOBILE_RE = re.compile(r"(?<!\d)(?:\+?86[\s-]?)?1[3-9]\d(?:[\s-]?\d{4}){2}(?!\d)")
# 座机：区号 0xx/0xxx + 7~8 位号码
_LANDLINE_RE = re.compile(r"(?<!\d)0\d{2,3}[\s-]?\d{7,8}(?!\d)")
# 邮箱
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# 18 位身份证号（末位可为 X）
_ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")

# (占位符前缀, 正则)；顺序即执行顺序
_PII_PATTERNS = (
    ("EMAIL", _EMAIL_RE),
    ("ID", _ID_RE),
    ("PHONE", _MOBILE_RE),
    ("PHONE", _LANDLINE_RE),
)


def mask_pii(text: str) -> tuple[str, dict[str, str]]:
    """把文本中的 PII 替换为占位符。

    :return: (脱敏后的文本, mapping)；mapping 为 {占位符: 原始值}
    """
    mapping: dict[str, str] = {}
    reverse: dict[str, str] = {}  # 原始值 -> 占位符（同一值复用同一占位符）
    counters: dict[str, int] = {}

    def _sub(kind: str, match: re.Match) -> str:
        value = match.group(0)
        placeholder = reverse.get(value)
        if placeholder is None:
            counters[kind] = counters.get(kind, 0) + 1
            placeholder = f"[{kind}_{counters[kind]}]"
            reverse[value] = placeholder
            mapping[placeholder] = value
        return placeholder

    for kind, pattern in _PII_PATTERNS:
        text = pattern.sub(lambda m, k=kind: _sub(k, m), text)
    return text, mapping


def extract_contacts(text: str) -> dict[str, str | None]:
    """从简历原文直接提取联系电话与邮箱（正则，不经 LLM）。

    多个号码时取首个（优先手机号，无手机号才取座机）；未识别返回 None。
    """
    mobile = _MOBILE_RE.search(text)
    landline = _LANDLINE_RE.search(text)
    email = _EMAIL_RE.search(text)
    first_phone = (mobile or landline).group(0) if (mobile or landline) else None
    return {
        "phone": first_phone,
        "email": email.group(0) if email else None,
    }


def restore_pii(value: str, mapping: dict[str, str]) -> str:
    """把字符串中的占位符还原为真实值。"""
    for placeholder, real in mapping.items():
        if placeholder in value:
            value = value.replace(placeholder, real)
    return value


def restore_pii_in_json(raw: str, mapping: dict[str, str]) -> str:
    """对 LLM 返回的 JSON 字符串做全量占位符还原（递归处理所有字符串字段）。"""
    if not mapping:
        return raw
    data = json.loads(raw)
    return json.dumps(_walk(data, mapping), ensure_ascii=False)


def _walk(node: Any, mapping: dict[str, str]) -> Any:
    if isinstance(node, str):
        return restore_pii(node, mapping)
    if isinstance(node, dict):
        return {k: _walk(v, mapping) for k, v in node.items()}
    if isinstance(node, list):
        return [_walk(item, mapping) for item in node]
    return node
