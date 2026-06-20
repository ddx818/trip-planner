"""启动脚本"""

# ⚠️ 必须在所有其他导入之前加载 .env，确保 LangSmith 环境变量在 LangChain 初始化前生效
from dotenv import load_dotenv
load_dotenv()

import uvicorn
from app.config import get_settings

if __name__ == "__main__":
    settings = get_settings()
    
    uvicorn.run(
        "app.api.main:app",
        host=settings.host,
        port=settings.port,
        reload=True,
        log_level=settings.log_level.lower()
    )

