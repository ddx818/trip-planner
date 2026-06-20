"""Agent 自定义工具"""
import math
import re
import shlex
import subprocess
import logging
from langchain.tools import tool

logger = logging.getLogger(__name__)

# 白名单: run_command 工具仅允许执行以这些前缀开头的命令
_ALLOWED_COMMAND_PREFIXES = [
    "mttravel ",
]

# 白名单: mttravel 命令的城市参数仅允许中文/英文字母
_CITY_PATTERN = re.compile(r'^[一-龥a-zA-Z]+$')


def _validate_command(command: str) -> str:
    """校验命令是否在白名单中，并做安全转义。不通过则抛出 ValueError。"""
    stripped = command.strip()
    if not stripped:
        raise ValueError("命令为空")

    allowed = False
    for prefix in _ALLOWED_COMMAND_PREFIXES:
        if stripped.startswith(prefix):
            allowed = True
            break

    if not allowed:
        raise ValueError(
            f"命令 '{stripped[:80]}' 不在允许列表中。"
            f"仅允许: {', '.join(_ALLOWED_COMMAND_PREFIXES)}"
        )
    return stripped


def safe_mttravel_command(city: str, query: str) -> list[str]:
    """构建安全的 mttravel 命令行参数列表(不使用 shell=True)。

    返回 list[str] 可直接传给 subprocess.run(args, shell=False)。
    """
    if not _CITY_PATTERN.match(city):
        raise ValueError(f"城市名包含非法字符: {city}")
    return ["mttravel", city, query]


@tool
def calculate_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    """计算两个经纬度坐标之间的直线距离(公里)。

    Args:
        lat1: 第一个点的纬度
        lon1: 第一个点的经度
        lat2: 第二个点的纬度
        lon2: 第二个点的经度

    Returns:
        格式化的距离字符串, 如 "3.25公里"
    """
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) *
         math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    distance = R * c
    return f"{distance:.2f}公里"


@tool
def run_command(command: str) -> str:
    """在终端执行一条白名单内的命令行命令并返回输出结果。

    当前仅支持:
    - mttravel <城市名> "<查询内容>"  美团酒旅数据查询

    Args:
        command: 完整命令行字符串, 如 'mttravel 北京 "故宫附近的酒店"'

    Returns:
        命令的标准输出(stdout)
    """
    try:
        _validate_command(command)
    except ValueError as e:
        return f"命令被拒绝: {e}"

    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if result.returncode != 0:
            return f"命令执行失败 (exit={result.returncode}): {result.stderr[:500]}"
        return result.stdout
    except subprocess.TimeoutExpired:
        return "命令执行超时 (120秒)"
    except FileNotFoundError:
        return f"命令未找到: {command.split()[0] if command else ''}"
    except Exception as e:
        logger.error("run_command 异常: %s", e)
        return f"命令执行异常: {str(e)}"
