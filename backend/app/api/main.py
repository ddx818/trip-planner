"""FastAPI主应用"""
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from ..config import get_settings, validate_config, print_config, setup_logging
from .routes import trip, poi, map as map_routes

# 初始化日志系统 (必须在其他模块之前调用)
setup_logging()
logger = logging.getLogger(__name__)

settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="基于 LangChain + LangGraph 的智能旅行规划助手API",
    docs_url="/docs",
    redoc_url="/redoc"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.get_cors_origins_list(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(trip.router, prefix="/api")
app.include_router(poi.router, prefix="/api")
app.include_router(map_routes.router, prefix="/api")


@app.on_event("startup")
async def startup_event():
    logger.info("=" * 60)
    logger.info("%s v%s 启动中...", settings.app_name, settings.app_version)
    logger.info("=" * 60)

    print_config()

    try:
        validate_config()
        logger.info("配置验证通过")
    except ValueError as e:
        logger.error("配置验证失败:\n%s", e)
        raise

    logger.info("API文档: http://localhost:%s/docs", settings.port)
    logger.info("ReDoc: http://localhost:%s/redoc", settings.port)
    logger.info("=" * 60)


@app.on_event("shutdown")
async def shutdown_event():
    logger.info("应用正在关闭...")


@app.get("/")
async def root():
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "status": "running",
        "docs": "/docs",
        "redoc": "/redoc"
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "service": settings.app_name,
        "version": settings.app_version
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "app.api.main:app",
        host=settings.host,
        port=settings.port,
        reload=True
    )
