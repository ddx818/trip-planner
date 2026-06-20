"""LLM服务模块"""
import os
import logging
import threading
from langchain_deepseek import ChatDeepSeek

logger = logging.getLogger(__name__)

_llm_instance: ChatDeepSeek | None = None
_init_lock = threading.Lock()


def get_llm() -> ChatDeepSeek:
    """获取 ChatDeepSeek 实例(线程安全单例)"""
    global _llm_instance

    if _llm_instance is not None:
        return _llm_instance

    with _init_lock:
        if _llm_instance is not None:
            return _llm_instance

        api_key = os.getenv("LLM_API_KEY")
        if not api_key:
            raise ValueError(
                "LLM_API_KEY 未配置，请在 .env 文件中设置 LLM_API_KEY 环境变量"
            )

        model = os.getenv("LLM_MODEL_ID", "deepseek-chat")
        base_url = os.getenv("LLM_BASE_URL", None)

        try:
            kwargs = {"model": model, "api_key": api_key}
            if base_url:
                kwargs["base_url"] = base_url
            _llm_instance = ChatDeepSeek(**kwargs)
            logger.info("LLM服务初始化成功, model=%s", _llm_instance.model_name)
        except Exception as e:
            logger.error("LLM服务初始化失败: %s", e)
            raise RuntimeError(
                f"ChatDeepSeek 初始化失败，请检查 LLM_API_KEY 和 LLM_MODEL_ID 配置: {e}"
            ) from e

    return _llm_instance


def reset_llm():
    """重置LLM实例(用于测试或重新配置)"""
    global _llm_instance
    with _init_lock:
        _llm_instance = None
        logger.info("LLM实例已重置")
