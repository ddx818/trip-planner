"""Haversine 距离计算测试"""
import pytest

# 从 trip_planner_agent 导出纯函数
from app.agents.trip_planner_agent import _haversine_km


class TestHaversine:
    """_haversine_km 纯函数单元测试"""

    def test_same_point_zero_distance(self):
        """同一点距离为 0"""
        assert _haversine_km(39.9, 116.4, 39.9, 116.4) == pytest.approx(0, abs=0.01)

    def test_beijing_short_distance(self):
        """故宫 → 天坛 (约 4km)"""
        dist = _haversine_km(39.918, 116.397, 39.886, 116.407)
        assert 2 < dist < 8

    def test_beijing_long_distance(self):
        """故宫 → 八达岭长城 (约 60km)"""
        dist = _haversine_km(39.918, 116.397, 40.358, 116.017)
        assert 50 < dist < 80

    def test_shanghai_hangzhou(self):
        """上海 → 杭州 (约 165km)"""
        dist = _haversine_km(31.23, 121.47, 30.29, 120.15)
        assert 150 < dist < 180

    def test_zero_coordinates(self):
        """(0,0) → (0,0)"""
        assert _haversine_km(0, 0, 0, 0) == pytest.approx(0, abs=0.01)

    def test_nearby_points(self):
        """相邻景点距离合理 (约 500m)"""
        # 两个很近的点
        dist = _haversine_km(39.918, 116.397, 39.919, 116.396)
        assert 0 < dist < 1


@pytest.mark.unit
def test_haversine_below_review_threshold():
    """Haversine 距离 < 15km — 审查应通过"""
    dist = _haversine_km(39.918, 116.397, 39.886, 116.407)
    assert dist < 15


@pytest.mark.unit
def test_haversine_above_review_threshold():
    """Haversine 距离 >= 15km — 审查应驳回"""
    dist = _haversine_km(39.918, 116.397, 40.358, 116.017)
    assert dist >= 15
