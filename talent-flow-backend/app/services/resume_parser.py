"""
简历解析服务

输入：简历本地路径、职位要求项及判定标准的列表
输出：结构化 JSON（基本信息 + 职位匹配建议）

采用 LangChain LCEL 编排：
    preprocess（读取简历文本） → classify（LLM 抽取与匹配） → validate（输出校验）

依赖安装：
    pip install langchain langchain-openai python-dotenv pydantic pypdf

需要在 .env 中配置：
    LLM_MODEL=qwen-max
    OPENAI_API_KEY=sk-xxx
    OPENAI_API_BASE=https://dashscope.aliyuncs.com/compatible-mode/v1
"""
from __future__ import annotations

import json
import os
import re
import zipfile
from html import unescape
from typing import List, Literal

from langchain_core.output_parsers import PydanticOutputParser
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from pydantic import BaseModel, Field

from ..core.config import settings
from ..core.logging_config import get_logger, reset_prompt_version, set_prompt_version
from ..core.pii import extract_contacts, mask_pii, restore_pii_in_json
from ..llm import get_model_client
from ..llm.parse_retry import invoke_with_parse_retry

logger = get_logger("resume-parser")

# 简历文本截断上限，避免超出 LLM 上下文
MAX_RESUME_CHARS = 8000
# 要求项列表（含判定标准）截断上限：与简历文本截断同属上下文超限防御
MAX_REQUIREMENTS_CHARS = 4000


# ---------- 输出 Schema（输出校验依据） ----------
class BasicInfo(BaseModel):
    """候选人基本信息

    电话与邮箱不由 LLM 提取（隐私最小化 + 避免编造），由 parse_resume 用正则
    从原文直接提取后回填，因此 Schema 中不包含这两个字段。
    """

    name: str | None = Field(None, description="姓名；未识别到则为 null")
    experience: str | None = Field(None, description="工作年限，如「5-10年」；未识别到则为 null")


class MatchSuggestion(BaseModel):
    """单条职位匹配建议"""

    name: str = Field(description="要求项名称，与输入要求项保持一致")
    suggestion: Literal["满足", "不满足", "证据不足"] = Field(description="匹配建议：满足/不满足/证据不足")
    evidence: str = Field("", description="匹配依据，引用简历原文关键内容；无依据则为空字符串")


class AnalysisPoint(BaseModel):
    """优势/风险条目：point 是结论，evidence 必须引用简历原文关键内容。
    业务层强制约束：evidence 为空或太短的优势条目会被过滤掉，不写入最终结果。
    evidence 不做 min_length 校验：LLM 返回空证据时不应让整个解析失败，交由 _validate 过滤。"""

    point: str = Field(..., max_length=100, description="结论要点，如 '5 年 Python 后端经验'")
    evidence: str = Field("", max_length=200, description="证据，直接引用简历原文；为空的优势在 _validate 中被剔除")


class ResumeParseResult(BaseModel):
    """简历解析结果"""

    basic: BasicInfo = Field(description="候选人基本信息")
    suggestions: List[MatchSuggestion] = Field(description="职位匹配建议列表")
    advantages: List[AnalysisPoint] = Field(default_factory=list, description="候选人优势（带证据），无证据的优势不出现")
    risks: List[AnalysisPoint] = Field(default_factory=list, description="需要关注的风险/短板（带证据）")


# ---------- OCR 兜底阈值（配置统一走 config.settings，可在 .env 覆盖） ----------
OCR_MIN_CHARS = settings.OCR_MIN_CHARS
OCR_ENABLED = settings.OCR_ENABLED


def _extract_pdf_text(path: str) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ValueError("解析 PDF 需要安装 pypdf：pip install pypdf") from e
    reader = PdfReader(path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)

    # 扫描件兜底：pypdf 抽不到足够文本时，尝试 OCR
    if OCR_ENABLED and len(text.strip()) < OCR_MIN_CHARS:
        try:
            from . import ocr as _ocr
        except ImportError:
            _ocr = None
        if _ocr and _ocr.ocr_available():
            ocr_text = _ocr.ocr_pdf(path)
            if ocr_text and len(ocr_text) > len(text):
                text = ocr_text
    return text


def _extract_docx_text(path: str) -> str:
    # DOCX 是 zip 包，正文在 word/document.xml，标准库即可提取
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
    xml = re.sub(r"</w:p>", "\n", xml)  # 段落换行
    return unescape(re.sub(r"<[^>]+>", "", xml))


def _extract_image_text(path: str) -> str:
    """对 jpg/png/jpeg 等图片简历直接走 OCR"""
    try:
        from . import ocr as _ocr
    except ImportError:
        _ocr = None
    if not _ocr or not _ocr.ocr_available():
        raise ValueError(
            "图片简历需要 OCR 依赖，请先安装：pip install rapidocr-onnxruntime pillow"
        )
    with open(path, "rb") as f:
        return _ocr.ocr_image_bytes(f.read())


# 图片简历支持的扩展名
_IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def extract_text(path: str) -> str:
    """按扩展名提取简历文本，支持 pdf/docx/txt/md/jpg/png（图片走 OCR）"""
    if not os.path.isfile(path):
        raise ValueError(f"简历文件不存在：{path}")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        text = _extract_pdf_text(path)
    elif ext == ".docx":
        text = _extract_docx_text(path)
    elif ext in (".txt", ".md"):
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            text = f.read()
    elif ext in _IMAGE_EXTS:
        text = _extract_image_text(path)
    elif ext == ".doc":
        raise ValueError("暂不支持旧版 .doc 格式，请另存为 .docx 或 .pdf 后重试")
    else:
        raise ValueError(f"不支持的简历格式：{ext}")
    return text.strip()


# ---------- 步骤 1：预处理 ----------
def preprocess(payload: dict) -> dict:
    """格式化简历文本与要求项列表（文本可能已由 parse_resume 预提取并脱敏）"""
    text = payload.get("resume_text") or extract_text(payload["resume_path"])
    if not text:
        raise ValueError("未能从简历中提取到文本内容")

    req_lines = []
    for i, r in enumerate(payload["requirements"], 1):
        name = r.get("name") if isinstance(r, dict) else getattr(r, "name", "")
        standard = (
            r.get("standard") if isinstance(r, dict) else getattr(r, "standard", None)
        ) or "（无判定标准）"
        line = f"{i}. {name}：{standard}"
        # 岗位标准知识库注入：判定标准与证据要求来自已发布标准条目
        extra = r.get("standard_ref") if isinstance(r, dict) else None
        evidence = r.get("required_evidence") if isinstance(r, dict) else None
        if extra:
            line += f"（岗位标准判定：{extra}）"
        if evidence:
            line += f"（需证明材料：{evidence}）"
        req_lines.append(line)

    return {
        "resume_text": text[:MAX_RESUME_CHARS],
        # 要求项列表同样截断：超长要求清单不至于把 prompt 顶出上下文窗口
        "requirements_text": ("\n".join(req_lines) or "（无要求项）")[:MAX_REQUIREMENTS_CHARS],
    }


# ---------- 步骤 2：信息抽取与匹配（LLM 提示词 + 输出 Parser） ----------
parser = PydanticOutputParser(pydantic_object=ResumeParseResult)

system_prompt = """你是一名资深简历解析专家。基于用户提供的简历文本，完成四项任务：
一、提取候选人基本信息：姓名、工作年限（联系电话与邮箱由系统自动提取，无需输出）
二、按给定的职位要求项列表（含判定标准），逐项判断候选人匹配情况
三、列出候选人优势（advantages）：从简历中提炼与岗位要求匹配最突出的 1-5 点。每点必须附 evidence，直接引用简历原文的关键内容，不得编造。如果简历中找不到足够证据支撑某一优势，宁可少写也不要硬凑
四、列出需关注的风险（risks）：候选人经验不足、技能缺失或明显短板 0-5 点。风险分两类，evidence 规则不同：
  - 短板类风险：简历中有内容能直接佐证的不足（如某段经历暴露的短板），evidence 必须直接引用简历原文
  - 缺失类风险（简历未体现某技能/经验）：简历中不存在相关内容，天生没有原文可引用，evidence 必须填空字符串 ""，严禁用简历中任何其他内容（如相邻的、相似的技术栈经历）充当证据
  若简历中无明显风险则返回空数组

硬性规则：
0. 简历文本中的电话号码、邮箱、身份证号已脱敏为 [PHONE_1]、[EMAIL_1]、[ID_1] 形式的占位符：引用原文（evidence）时原样保留占位符，严禁自行猜测或还原真实值；不要尝试提取或输出电话、邮箱
1. 基本信息必须来自简历原文，未识别到的字段填 null，严禁编造
2. 匹配建议只能是：满足/不满足/证据不足
   - 满足：简历中有明确证据支持该要求项
   - 不满足：简历中有明确证据表明候选人不具备该要求项（如明确写着「未使用过」「无相关经验」，或工作经历方向明显不符）
   - 证据不足：简历中没有提及该要求项相关内容，或现有信息不足以判断。简历未提及某项要求时，一律判为「证据不足」，不得判为「不满足」
3. 匹配依据、优势/短板类风险的 evidence 必须直接引用简历原文；没有依据时填空字符串或直接省略该条目。判为「不满足」时，evidence 必须是能证明候选人不具备该项的原文，找不到此类原文就必须改判「证据不足」
4. 优势（advantages）没有证据的条目不得出现，evidence 为空或太短（少于 6 字）的优势必须直接省略，不能返回
5. 缺失类风险（「简历未体现 X」「缺少 X」）evidence 必须为空字符串；短板类风险 evidence 较弱时可以保留条目，但不得虚构或挪用无关原文
6. 逐项输出所有要求项，name 与输入保持完全一致，不要遗漏、不要新增
7. 严格按指定 JSON 格式输出，不要附加任何额外说明

{format_instructions}
"""

classify_prompt = ChatPromptTemplate.from_messages(
    [
        ("system", system_prompt),
        (
            "user",
            "简历文本：\n{resume_text}\n\n职位要求项列表（含判定标准）：\n{requirements_text}",
        ),
    ]
).partial(format_instructions=parser.get_format_instructions())


# ---------- 步骤 3：输出校验 ----------
# 优势 evidence 最小长度：短于此值视为"没有证据"，该优势必须被过滤掉
# 风险 evidence 放宽（可能简历未明确提及某风险，但仍保留条目提醒 HR 核实）
_ADVANTAGE_MIN_EVIDENCE_CHARS = 6
# 「不满足」必须有能证明不具备该项的原文；证据缺失或过短说明简历未提及，统一改判「证据不足」
_NEGATIVE_MIN_EVIDENCE_CHARS = 6

# 缺失类风险模式：结论是"简历中不存在相关内容"，不可能有原文证据，
# 命中即强制清空 evidence，防止 LLM 挪用相邻技能经历充当证据
_ABSENCE_RISK_PATTERN = re.compile(
    r"未体现|未提及|未见|未发现|未涉及|缺少|缺乏|没有.{0,8}(经验|经历|背景|基础|使用|项目)"
)


def _validate(result: ResumeParseResult, requirement_names: List[str]) -> str:
    """业务层额外校验：
    1. 建议项与输入要求项一一对齐（缺失补齐，多余剔除）
    2. 无证据的「不满足」改判「证据不足」：简历未提及不能等同于候选人确实不具备
    3. 优势强制证据过滤：evidence 为空或太短的优势必须移除，返回空数组而非保留无证据条目
    4. 风险保留但分型处理：缺失类风险（「简历未体现 X」）强制清空 evidence；
       短板类风险保留原 evidence 供 HR 核实
    """
    # ---- 建议项对齐 ----
    by_name = {s.name: s for s in result.suggestions}
    aligned: List[MatchSuggestion] = []
    for name in requirement_names:
        if name in by_name:
            s = by_name[name]
            evidence = s.evidence or ""
            suggestion = s.suggestion
            # 判为不满足但没有可引用的反向证据 → 证据不足
            if suggestion == "不满足" and len(evidence.strip()) < _NEGATIVE_MIN_EVIDENCE_CHARS:
                suggestion = "证据不足"
            aligned.append(
                MatchSuggestion(
                    name=name,
                    suggestion=suggestion,
                    evidence=evidence,
                )
            )
        else:
            aligned.append(MatchSuggestion(name=name, suggestion="证据不足", evidence=""))
    result.suggestions = aligned

    # ---- 优势强制证据过滤 ----
    # 规则：evidence 必须非空且不少于 _ADVANTAGE_MIN_EVIDENCE_CHARS 字符
    result.advantages = [
        a for a in (result.advantages or [])
        if a.evidence and len(a.evidence.strip()) >= _ADVANTAGE_MIN_EVIDENCE_CHARS and a.point.strip()
    ]

    # ---- 风险分型处理 ----
    # 缺失类风险（简历未体现 X）evidence 强制清空；其余风险保留 evidence 但 point 必须非空
    cleaned_risks: List[AnalysisPoint] = []
    for r in (result.risks or []):
        if not r.point.strip():
            continue
        if _ABSENCE_RISK_PATTERN.search(r.point):
            cleaned_risks.append(AnalysisPoint(point=r.point.strip(), evidence=""))
        else:
            cleaned_risks.append(r)
    result.risks = cleaned_risks

    return json.dumps(result.model_dump(), ensure_ascii=False)


# ---------- 编排 chain ----------
def build_chain(requirement_names: List[str]):
    """构建 LCEL chain：preprocess → classify_prompt → llm → parser → validate"""
    llm = get_model_client().chat_model
    return (
        RunnableLambda(preprocess)
        | classify_prompt
        | llm
        | parser
        | RunnableLambda(lambda r: _validate(r, requirement_names))
    )


def parse_resume(resume_path: str, requirements: list) -> str:
    """
    对外接口

    JSON 解析失败（模型输出不合规）时自动重试一次；再失败抛出原异常，
    由调用方降级转人工：resume_tasks.run_parse 捕获后置 status=review 等待 HR 手动补全。

    :param resume_path: 简历本地路径（支持 pdf/docx/txt/md）
    :param requirements: 职位要求项列表，元素为 dict（含 name、standard）或对象（含 .name/.standard 属性）
    :return: 结构化 JSON 字符串，含 basic（基本信息）与 suggestions（职位匹配建议列表）
    """
    requirement_names = [
        (r.get("name") if isinstance(r, dict) else getattr(r, "name", "")) or ""
        for r in requirements
    ]
    # 隐私最小化：先提取文本并脱敏（电话/邮箱/身份证号 → 占位符），真实 PII 不出本进程
    text = extract_text(resume_path)
    if not text:
        raise ValueError("未能从简历中提取到文本内容")
    # 联系电话/邮箱由代码从原文直接提取，不经 LLM（避免编造，也避免真实值进入模型请求）
    contacts = extract_contacts(text)
    masked_text, pii_mapping = mask_pii(text)
    # 标记本次使用的提示词版本，写入 LLM 结构化日志，便于定位「当时用的是哪一版」
    prompt_token = set_prompt_version("resume_parse/v4")
    try:
        raw = invoke_with_parse_retry(
            build_chain(requirement_names),
            {
                "resume_path": resume_path,
                "resume_text": masked_text[:MAX_RESUME_CHARS],
                "requirements": requirements,
            },
            logger=logger,
            tag="简历解析",
        )
        # 模型返回后按 mapping 全量还原占位符（evidence 引用），再回填代码提取的联系方式
        data = json.loads(restore_pii_in_json(raw, pii_mapping))
        basic = data.get("basic") or {}
        if contacts.get("phone"):
            basic["phone"] = contacts["phone"]
        if contacts.get("email"):
            basic["email"] = contacts["email"]
        data["basic"] = basic
        return json.dumps(data, ensure_ascii=False)
    finally:
        reset_prompt_version(prompt_token)


# if __name__ == "__main__":
#     sample_reqs = [
#         {"name": "Python 开发经验", "standard": "简历中体现 3 年以上 Python 项目经验"},
#         {"name": "网络协议", "standard": "熟悉网络协议，网络运维相关经验"},
#     ]
#     print(parse_resume(r"C:\Users\86134\Downloads\lyr.pdf", sample_reqs))
