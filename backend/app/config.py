"""配置管理模块"""
import os
import logging
from typing import List
from pydantic_settings import BaseSettings
from dotenv import load_dotenv

load_dotenv()


class Settings(BaseSettings):
    """应用配置"""

    # 应用基本配置
    app_name: str = "HelloAgents智能旅行助手"
    app_version: str = "1.0.0"
    debug: bool = False

    # 服务器配置
    host: str = "0.0.0.0"
    port: int = 8000

    # CORS配置
    cors_origins: str = "http://localhost:5173,http://localhost:3000,http://127.0.0.1:5173,http://127.0.0.1:3000"

    # 高德地图API配置
    amap_api_key: str = ""
    mcp_server_url: str = "https://mcp.amap.com/mcp"

    # Unsplash API配置
    unsplash_access_key: str = ""
    unsplash_secret_key: str = ""

    # LLM配置
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4"

    # 速率限制
    rate_limit_requests: int = 10          # 每窗口最大请求数
    rate_limit_window_seconds: int = 60    # 时间窗口(秒)
    max_concurrent_requests: int = 5       # 最大并发请求数
    request_timeout_seconds: int = 300     # 单请求整体超时(秒)
    node_timeout_seconds: int = 120        # 单节点超时(秒)
    circuit_breaker_failures: int = 5      # 熔断器连续失败阈值
    circuit_breaker_window: int = 300      # 熔断器时间窗口(秒)

    # 日志配置
    log_level: str = "INFO"

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"

    def get_cors_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(',')]


settings = Settings()


def get_settings() -> Settings:
    return settings


def setup_logging() -> None:
    """配置结构化日志"""
    from pathlib import Path
    from datetime import datetime

    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    fmt = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"

    # 确保日志目录存在
    log_dir = Path(__file__).parent.parent / "data" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / f"app_{datetime.now().strftime('%Y%m%d')}.log"

    logging.basicConfig(
        level=level,
        format=fmt,
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(str(log_file), encoding="utf-8"),
        ],
    )
    # 抑制第三方库的 DEBUG 日志
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def validate_config():
    """验证配置是否完整"""
    errors = []
    warnings = []

    if not settings.amap_api_key:
        errors.append("AMAP_API_KEY未配置")

    llm_api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not llm_api_key:
        warnings.append("LLM_API_KEY或OPENAI_API_KEY未配置,LLM功能可能无法使用")

    if errors:
        error_msg = "配置错误:\n" + "\n".join(f"  - {e}" for e in errors)
        raise ValueError(error_msg)

    if warnings:
        for w in warnings:
            logging.getLogger(__name__).warning("配置警告: %s", w)

    return True


def print_config():
    """打印当前配置(隐藏敏感信息)"""
    logger = logging.getLogger(__name__)
    logger.info("应用名称: %s", settings.app_name)
    logger.info("版本: %s", settings.app_version)
    logger.info("服务器: %s:%s", settings.host, settings.port)
    logger.info("高德地图API Key: %s", "已配置" if settings.amap_api_key else "未配置")
    logger.info("MCP Server URL: %s", settings.mcp_server_url)

    llm_api_key = os.getenv("LLM_API_KEY")
    logger.info("LLM API Key: %s", "已配置" if llm_api_key else "未配置")
    logger.info("LLM Model: %s", os.getenv("LLM_MODEL_ID", "deepseek-chat"))
    logger.info("速率限制: %s次/%s秒, 最大并发: %s, 请求超时: %s秒",
                settings.rate_limit_requests, settings.rate_limit_window_seconds,
                settings.max_concurrent_requests, settings.request_timeout_seconds)
