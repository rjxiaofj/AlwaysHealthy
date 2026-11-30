import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1.router import api_router, health_router
from app.core.config import get_settings
from app.core.exceptions import AppError
from app.core.logging import get_logger, setup_logging
from app.core import runtime_config
from app.db.checkpointer import close_checkpointer, get_checkpointer
from app.db.session import SessionLocal, init_models
from app.graph.deps import GraphDeps
from app.integrations.llm_client import get_llm
from app.services import knowledge_service
from app.services.graph_service import GraphService
from app.tools.knowledge_base.retriever import get_retriever

settings = get_settings()
log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    if settings.env == "dev":
        await init_models()

    # 后台在线改过的模型参数在这里覆盖进内存，重启后仍生效
    runtime_config.load_overrides()

    retriever = get_retriever()
    llm = get_llm()
    checkpointer = await get_checkpointer()
    deps = GraphDeps(
        session_factory=SessionLocal,
        retriever=retriever,
        llm=llm,
    )
    app.state.retriever = retriever
    app.state.llm = llm
    # 后台改知识库时要就地换掉图持有的检索实例，这里把 deps 暴露出来
    app.state.graph_deps = deps
    app.state.graph_service = GraphService(deps, checkpointer)
    async with SessionLocal() as session:
        synced = await knowledge_service.sync_sources(session)
    log.info(
        "app ready retriever_chunks=%s checkpointer=%s knowledge_synced=%s",
        getattr(retriever, "size", 0),
        settings.checkpointer,
        synced,
    )

    yield

    await close_checkpointer()


app = FastAPI(title=settings.app_name, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def attach_request_id(request: Request, call_next):
    request.state.request_id = f"req_{uuid.uuid4().hex[:16]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(AppError)
async def handle_app_error(request: Request, exc: AppError):
    return exc.to_response(getattr(request.state, "request_id", ""))


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError):
    fields = [".".join(str(part) for part in item["loc"][1:]) for item in exc.errors()]
    return JSONResponse(
        status_code=422,
        content={
            "code": "INVALID_HEALTH_DATA",
            "message": "请求参数不符合要求: " + "、".join(fields),
            "data": {"fields": fields},
            "request_id": getattr(request.state, "request_id", ""),
        },
    )


@app.exception_handler(Exception)
async def handle_unexpected(request: Request, exc: Exception):
    log.exception("unhandled error request_id=%s", getattr(request.state, "request_id", ""))
    return JSONResponse(
        status_code=500,
        content={
            "code": "INTERNAL_ERROR",
            "message": "服务器处理失败，请稍后重试",
            "data": None,
            "request_id": getattr(request.state, "request_id", ""),
        },
    )


app.include_router(api_router, prefix=settings.api_prefix)
app.include_router(health_router)

# 前端已拆成独立静态容器（frontend/Dockerfile，监听 8085），
# 后端只提供接口，不再托管 dist。跨端口靠 CORS_ORIGINS 放行前端源。
