"""pytest 共享 fixtures"""
import pytest
import sys
from pathlib import Path

# 确保 backend 目录在 sys.path 中
backend_dir = Path(__file__).parent.parent
sys.path.insert(0, str(backend_dir))


@pytest.fixture
def sample_attractions_text():
    """模拟景点搜索返回的 JSON 文本"""
    return """
找到以下景点:
1. 故宫博物院 - 地址: 北京市东城区景山前街4号 - 位置: 116.397, 39.918
2. 天坛公园 - 地址: 北京市东城区天坛路 - 位置: 116.407, 39.886
3. 颐和园 - 地址: 北京市海淀区新建宫门路19号 - 位置: 116.272, 39.992
4. 八达岭长城 - 地址: 北京市延庆区 - 位置: 116.017, 40.358
"""


@pytest.fixture
def sample_daily_plans():
    """模拟 daily_planner_node 输出的分天计划"""
    return [
        {
            "date": "2026-06-01",
            "day_index": 0,
            "attractions": [
                {"name": "故宫博物院", "address": "北京市东城区景山前街4号",
                 "location": {"longitude": 116.397, "latitude": 39.918}},
                {"name": "天坛公园", "address": "北京市东城区天坛路",
                 "location": {"longitude": 116.407, "latitude": 39.886}},
            ]
        },
        {
            "date": "2026-06-02",
            "day_index": 1,
            "attractions": [
                {"name": "颐和园", "address": "北京市海淀区新建宫门路19号",
                 "location": {"longitude": 116.272, "latitude": 39.992}},
                {"name": "八达岭长城", "address": "北京市延庆区",
                 "location": {"longitude": 116.017, "latitude": 40.358}},
            ]
        }
    ]
