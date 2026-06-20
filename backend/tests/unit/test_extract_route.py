"""路线摘要提取逻辑测试"""
import pytest

from app.agents.trip_planner_agent import _extract_route_summary


class TestExtractRouteSummary:
    """_extract_route_summary 纯函数单元测试

    函数实际行为:
    1. 尝试 json.loads 直接解析
    2. 失败则尝试 MCP ContentBlock 格式
    3. 从 data.route 取 distance, 从 route.transits[0] 或 route.paths[0] 取 duration/cost
    4. first 为 None 时返回 "{transport}, 未有路线数据"
    """

    def test_driving_route_with_paths(self):
        """驾车路线 — 有 paths 数组"""
        text = '{"route": {"distance": 12345, "paths": [{"duration": 1800, "cost": 15}]}}'
        result = _extract_route_summary(text, "驾车")
        assert "驾车" in result
        assert "12.3公里" in result
        assert "30分钟" in result

    def test_walking_route_with_paths(self):
        """步行路线 — 有 paths 数组"""
        text = '{"route": {"distance": 1500, "paths": [{"duration": 1200, "cost": 0}]}}'
        result = _extract_route_summary(text, "步行")
        assert "步行" in result
        assert "1.5公里" in result
        assert "20分钟" in result

    def test_transit_with_cost(self):
        """公共交通 — 有 transits 数组"""
        text = '{"route": {"distance": 8500, "transits": [{"duration": 2400, "cost": 4}]}}'
        result = _extract_route_summary(text, "公共交通")
        assert "公共交通" in result
        assert "8.5公里" in result
        assert "40分钟" in result

    def test_missing_transits_and_paths(self):
        """有 route 但没有 transits/paths → 返回 '未有路线数据'"""
        text = '{"route": {"distance": 5000}}'
        result = _extract_route_summary(text, "驾车")
        assert "驾车" in result
        assert "未有路线数据" in result

    def test_invalid_json_fallback(self):
        """无效 JSON 且超过 100 字符 → 返回 '{transport}, 距离未知'"""
        text = "x" * 101
        result = _extract_route_summary(text, "驾车")
        assert result == "驾车, 距离未知"

    def test_plain_text_short_no_json(self):
        """短文本(不可解析为JSON)直接返回"""
        text = "距离未知"
        result = _extract_route_summary(text, "步行")
        assert result == "距离未知"

    def test_plain_text_long_truncated(self):
        """超过 100 字符的非JSON文本返回截断摘要"""
        long_text = "x" * 150
        result = _extract_route_summary(long_text, "驾车")
        assert len(result) < 150


@pytest.mark.unit
def test_extract_route_empty_string():
    """空字符串处理"""
    result = _extract_route_summary("", "步行")
    assert result == ""  # 空字符串 len <= 100, 直接返回
