import time
from contextlib import asynccontextmanager
from pathlib import Path
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, text

from .core.config import settings
from .database import engine, init_db
from .core.logging_config import (
    get_logger,
    reset_request_id,
    reset_session_id,
    reset_user_id,
    set_request_id,
    set_session_id,
    set_user_id,
    setup_logging,
)
from .api import auth, candidates, departments, jobfits, jobs, kb, logs, matches, qa, requirements, resumes, tasks, templates
from .schemas.common import ApiResponse

# 模块导入即初始化：uvicorn --reload 启动/热重载后自动生效，日志写入 logs/ 目录
setup_logging()
access_logger = get_logger("http")
lifecycle_logger = get_logger("lifecycle")

# OpenAPI 文档按功能模块分组，与每个 router 的 tags 一一绑定
TAGS_METADATA = [
    {"name": "jobs", "description": "职位管理：职位的增删改查及候选人推进统计"},
    {"name": "departments", "description": "部门管理：部门增删改查，与职位关联"},
    {"name": "requirements", "description": "职位要求项：必备/加分技能、重要程度与判定标准"},
    {"name": "candidates", "description": "候选人管理：人才资料与 AI 匹配分维护"},
    {"name": "resumes", "description": "简历导入：上传简历文件并自动建候选人档案"},
    {"name": "templates", "description": "要求模板：复用招聘标准并一键应用到职位"},
    {"name": "matches", "description": "岗位匹配打分：岗位与候选人的匹配分维护"},
    {"name": "logs", "description": "日志：接收前端上报的异常日志并落盘"},
    {"name": "tasks", "description": "异步任务：LLM 接口返回 request_id，凭该 id 轮询处理状态与结果"},
    {"name": "kb", "description": "岗位标准知识库：标准条目维护、发布向量化、检索与索引重建"},
    {"name": "qa", "description": "招聘知识问答：制度检索、受限生成、引用校验与岗位能力问答"},
]


@asynccontextmanager
async def lifespan(_: FastAPI):
    lifecycle_logger.info(
        "应用启动 name=%s env=%s debug=%s", settings.APP_NAME, settings.APP_ENV, settings.APP_DEBUG
    )
    init_db()
    _migrate_qa_session_owner()
    lifecycle_logger.info("数据库初始化完成")
    # 构建岗位标准 BM25 内存索引（混合检索的关键词支路）
    _init_standard_bm25()
    _init_doc_bm25()
    yield
    lifecycle_logger.info("应用关闭")


def _init_standard_bm25() -> None:
    """启动时从已发布标准构建 BM25 索引，失败只告警不阻断。"""
    if not (settings.RAG_ENABLED and settings.RAG_BM25_ENABLED):
        return
    try:
        from app.database import SessionLocal
        from app.repositories import KbStandardRepository
        from app.rag.bm25 import get_standard_bm25
        from app.services.kb_service import standard_to_text

        db = SessionLocal()
        try:
            standards = KbStandardRepository(db).list_published()
            docs = [(str(s.id), standard_to_text(s)) for s in standards]
            get_standard_bm25().rebuild(docs)
            lifecycle_logger.info("BM25 索引构建完成 standards=%d", len(standards))
        finally:
            db.close()
    except Exception as e:
        lifecycle_logger.warning("BM25 索引构建失败，关键词支路降级：%s", e)


def _init_doc_bm25() -> None:
    """启动时从制度分段构建 BM25 索引，失败只告警不阻断。"""
    if not (settings.QA_ENABLED and settings.RAG_BM25_ENABLED):
        return
    try:
        from app.database import SessionLocal
        from app.services.doc_kb_service import rebuild_doc_bm25_from_db

        db = SessionLocal()
        try:
            count = rebuild_doc_bm25_from_db(db)
            lifecycle_logger.info("制度 BM25 索引构建完成 segments=%d", count)
        finally:
            db.close()
    except Exception as e:
        lifecycle_logger.warning("制度 BM25 索引构建失败，关键词支路降级：%s", e)


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _migrate_qa_session_owner() -> None:
    """qa_sessions 增量迁移：补 user_id 列 + 历史会话归属 hr_admin（幂等，启动时执行）。

    会话按用户隔离的前提是每行有归属；user_id 列晚于表结构上线，
    故对存量表 ALTER 补列，并把 NULL 归属的历史会话统一划给 user_id=1（hr_admin）。
    新库由 create_all 直接建全列，ALTER 分支自动跳过。
    """
    inspector = inspect(engine)
    if "qa_sessions" not in inspector.get_table_names():
        return
    columns = [c["name"] for c in inspector.get_columns("qa_sessions")]
    with engine.begin() as conn:
        if "user_id" not in columns:
            conn.execute(text("ALTER TABLE qa_sessions ADD COLUMN user_id INT NULL"))
            conn.execute(text("CREATE INDEX ix_qa_sessions_user_id ON qa_sessions (user_id)"))
        conn.execute(text("UPDATE qa_sessions SET user_id = 1 WHERE user_id IS NULL"))

app = FastAPI(
    title=settings.APP_NAME,
    description="TalentFlow 招聘后台 API，与前端 talent-flow 对接。功能模块按 OpenAPI tags 划分。",
    version="0.1.0",
    openapi_tags=TAGS_METADATA,
    lifespan=lifespan,
    redoc_url=None,  # /redoc 改为本地托管，见下方自定义路由
)

# ReDoc 静态资源目录（app/static/redoc.standalone.js），不依赖外网 CDN
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/redoc", include_in_schema=False)
def redoc_docs() -> HTMLResponse:
    """本地托管的 ReDoc 页面：脚本走 /static，避免 CDN 不可达导致白屏。"""
    return HTMLResponse(
        """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TalentFlow Backend - ReDoc</title>
<style>body { margin: 0; padding: 0; }</style>
</head>
<body>
<redoc spec-url="/openapi.json"></redoc>
<script src="/static/redoc.standalone.js"></script>
</body>
</html>"""
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _client_ip(request: Request) -> str:
    """获取真实客户端 IP：优先反向代理头，其次直连地址"""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "-"


@app.middleware("http")
async def context_middleware(request: Request, call_next):
    """请求上下文：记录前端会话/用户标识，供 LLM 结构化日志使用。

    request_id 由中间件为每个请求生成（uuid4，与 async_tasks.request_id 同一 id 空间），
    同步请求（如候选人确认事件）借此可追溯；异步任务接口在路由内用任务自身的
    request_id 覆盖，保证 LLM 结构化日志仍关联 async_tasks。
    访问日志规则：CORS 预检不记录；写操作全量记录；GET 仅记录非 2xx 或慢请求（>500ms），避免轮询刷屏。
    """
    method = request.method
    if method == "OPTIONS":
        # 预检请求不产生业务行为，跳过上下文绑定与访问日志，避免日志被刷屏
        return await call_next(request)

    session_token = set_session_id(request.headers.get("X-Session-ID"))
    user_token = set_user_id(request.headers.get("X-User-ID"))
    request_token = set_request_id(uuid.uuid4().hex)

    start = time.perf_counter()
    path, client = request.url.path, _client_ip(request)
    try:
        response = await call_next(request)
    except Exception:
        duration_ms = (time.perf_counter() - start) * 1000
        access_logger.exception(
            "%s %s -> 500 (unhandled) client=%s (%.0fms)", method, path, client, duration_ms
        )
        reset_session_id(session_token)
        reset_user_id(user_token)
        reset_request_id(request_token)
        raise

    duration_ms = (time.perf_counter() - start) * 1000
    code = response.status_code
    if method in ("POST", "PUT", "DELETE", "PATCH") or code >= 400 or duration_ms > 500:
        access_logger.info(
            "%s %s -> %s client=%s (%.0fms)", method, path, code, client, duration_ms
        )
    if code >= 500:
        access_logger.error("%s %s -> %s client=%s", method, path, code, client)
    reset_session_id(session_token)
    reset_user_id(user_token)
    reset_request_id(request_token)
    return response


@app.get("/health", response_model=ApiResponse[dict], tags=["jobs"], summary="健康检查")
def health():
    return ApiResponse.ok({"status": "ok", "env": settings.APP_ENV})


@app.get("/", response_model=ApiResponse[dict], tags=["jobs"], summary="根路径")
def root():
    return ApiResponse.ok(
        {
            "name": settings.APP_NAME,
            "docs": "/docs",
            "redoc": "/redoc",
            "openapi": "/openapi.json",
        }
    )


app.include_router(auth.router)
app.include_router(departments.router)
app.include_router(jobs.router)
app.include_router(requirements.router)
app.include_router(candidates.router)
app.include_router(resumes.router)
app.include_router(jobfits.router)
app.include_router(matches.router)
app.include_router(templates.router)
app.include_router(logs.router)
app.include_router(tasks.router)
app.include_router(kb.router)
app.include_router(qa.router)