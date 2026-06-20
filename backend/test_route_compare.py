"""对比测试: route_calculator_node 串行 vs 并发

精确追踪每次高德路线 API 调用，统计耗时。

运行方式:
  MCP Server 必须提前启动!
  cd backend
  python test_route_compare.py
"""
import asyncio
import time
import os
import sys

from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.models.schemas import TripRequest
from app.services.llm_service import get_llm
from app.services.amap_service import get_amap_tools
from app.agents.trip_state import TripState


# ===== 调用追踪（拦截 BaseTool.ainvoke）=====

class CallTracker:
    def __init__(self, label: str):
        self.label = label
        self.calls = []

    def record(self, tool_name: str, ok: bool, dur: float, err: str = ""):
        self.calls.append({"tool": tool_name, "ok": ok, "dur": dur, "err": err})

    def print_summary(self):
        total = len(self.calls)
        ok = sum(1 for c in self.calls if c["ok"])
        fail = total - ok
        total_dur = sum(c["dur"] for c in self.calls)
        print(f"\n{'='*60}")
        print(f"[{self.label}] 调用明细")
        print(f"  总次数: {total}  |  成功: {ok}  |  失败: {fail}  |  API合计: {total_dur:.1f}s")
        for i, c in enumerate(self.calls):
            tag = "OK" if c["ok"] else "FAIL"
            print(f"  [{i+1}] {c['dur']:.1f}s {tag}  {c['tool']}")
            if c["err"]:
                print(f"       错误: {c['err'][:80]}")


_active_tracker = None  # 当前活跃的追踪器


# 保存原始 ainvoke
from langchain_core.tools import BaseTool
_original_base_ainvoke = BaseTool.ainvoke


async def _traced_ainvoke(self, input, *args, **kwargs):
    """拦截 BaseTool.ainvoke, 记录所有 direction 工具的调用"""
    global _active_tracker
    is_direction = "direction" in getattr(self, "name", "")
    if is_direction and _active_tracker is not None:
        t0 = time.time()
        try:
            result = await _original_base_ainvoke(self, input, *args, **kwargs)
            dur = time.time() - t0
            _active_tracker.record(self.name, True, dur)
            return result
        except Exception as e:
            dur = time.time() - t0
            _active_tracker.record(self.name, False, dur, str(e))
            raise
    else:
        return await _original_base_ainvoke(self, input, *args, **kwargs)


def enable_tracing(tracker: CallTracker):
    global _active_tracker
    _active_tracker = tracker
    BaseTool.ainvoke = _traced_ainvoke


def disable_tracing():
    global _active_tracker
    _active_tracker = None
    BaseTool.ainvoke = _original_base_ainvoke


async def build_mock_state_with_tools():
    """构造测试 state, 含真实 MCP 工具"""
    request = TripRequest(
        city="北京",
        start_date="2026-05-20",
        end_date="2026-05-22",
        travel_days=3,
        transportation="公共交通",
        accommodation="经济型酒店",
        preferences=["历史文化", "美食"],
        free_text_input="",
        visited_filter="none",
    )
    model = get_llm()
    tools = await get_amap_tools()

    daily_plans = [
        {
            "date": "2026-05-20", "day_index": 0,
            "attractions": [
                {
                    "name": "故宫", "address": "北京市东城区景山前街4号",
                    "location": {"longitude": 116.397, "latitude": 39.916},
                },
                {
                    "name": "天安门广场", "address": "北京市东城区长安街",
                    "location": {"longitude": 116.391, "latitude": 39.906},
                },
                {
                    "name": "景山公园", "address": "北京市西城区景山西街44号",
                    "location": {"longitude": 116.396, "latitude": 39.925},
                },
            ],
        },
        {
            "date": "2026-05-21", "day_index": 1,
            "attractions": [
                {
                    "name": "颐和园", "address": "北京市海淀区新建宫门路19号",
                    "location": {"longitude": 116.275, "latitude": 39.992},
                },
                {
                    "name": "圆明园", "address": "北京市海淀区清华西路28号",
                    "location": {"longitude": 116.304, "latitude": 40.008},
                },
                {
                    "name": "北京大学", "address": "北京市海淀区颐和园路5号",
                    "location": {"longitude": 116.310, "latitude": 39.992},
                },
            ],
        },
        {
            "date": "2026-05-22", "day_index": 2,
            "attractions": [
                {
                    "name": "八达岭长城", "address": "北京市延庆区G6京藏高速58号出口",
                    "location": {"longitude": 116.017, "latitude": 40.362},
                },
                {
                    "name": "明十三陵", "address": "北京市昌平区十三陵镇",
                    "location": {"longitude": 116.230, "latitude": 40.265},
                },
                {
                    "name": "鸟巢", "address": "北京市朝阳区国家体育场南路1号",
                    "location": {"longitude": 116.396, "latitude": 39.993},
                },
            ],
        },
    ]

    return {
        "model": model, "tools": tools, "request": request,
        "attractions_result": "故宫、天安门广场、景山公园、颐和园、圆明园、北京大学、八达岭长城、明十三陵、鸟巢",
        "weather_result": "", "daily_plans": daily_plans,
        "review_result": "PASS", "review_round": 0,
        "recalled_plan_context": "", "recalled_hotel_context": "",
        "hotel_food_result": "", "trip_plan": None, "error": "",
    }


async def test_serial(state: TripState, tracker: CallTracker):
    from app.agents.trip_planner_agent import route_calculator_node

    enable_tracing(tracker)
    try:
        print(f"\n{'='*60}")
        print("[测试1] route_calculator_node — 串行 (for loop)")
        print("=" * 60)

        t0 = time.time()
        await route_calculator_node(state)
        elapsed = time.time() - t0

        print(f"\n总耗时: {elapsed:.1f}s")

        for day in state.get("daily_plans", []):
            for attr in day.get("attractions", []):
                route = attr.get("route_from_previous", "")
                if route:
                    print(f"  {attr['name']}: {route}")
    finally:
        disable_tracing()
    return elapsed


async def test_concurrent(state: TripState, tracker: CallTracker):
    from app.agents.trip_planner_agent import route_calculator_node_concurrent

    enable_tracing(tracker)
    try:
        print(f"\n{'='*60}")
        print("[测试2] route_calculator_node_concurrent — 并发 (asyncio.gather)")
        print("=" * 60)

        t0 = time.time()
        await route_calculator_node_concurrent(state)
        elapsed = time.time() - t0

        print(f"\n总耗时: {elapsed:.1f}s")

        for day in state.get("daily_plans", []):
            for attr in day.get("attractions", []):
                route = attr.get("route_from_previous", "")
                if route:
                    print(f"  {attr['name']}: {route}")
    finally:
        disable_tracing()
    return elapsed


async def main():
    print("=" * 60)
    print("路线计算节点对比测试 — 先串行, 后并发")
    print("=" * 60)
    print("城市: 北京 | 交通: 公共交通 | 3天各3个景点")
    print("路线对: 故宫→天安门, 天安门→景山, 颐和园→圆明园, 圆明园→北大, 长城→十三陵, 十三陵→鸟巢")

    # 串行：新 state（避免结果被写入影响）
    state_serial = await build_mock_state_with_tools()
    tracker_serial = CallTracker("串行 (for loop)")

    # 并发：新 state
    state_concurrent = await build_mock_state_with_tools()
    tracker_concurrent = CallTracker("并发 (asyncio.gather)")

    t_serial = await test_serial(state_serial, tracker_serial)
    t_concurrent = await test_concurrent(state_concurrent, tracker_concurrent)

    tracker_serial.print_summary()
    tracker_concurrent.print_summary()

    s_total = sum(c["dur"] for c in tracker_serial.calls)
    c_total = sum(c["dur"] for c in tracker_concurrent.calls)

    print(f"\n{'='*60}")
    print("最终对比")
    print("=" * 60)
    print(f"{'指标':<22} {'串行':>10} {'并发':>10}")
    print("-" * 42)
    print(f"{'总耗时':<22} {t_serial:>8.1f}s {t_concurrent:>8.1f}s")
    print(f"{'API调用次数':<22} {len(tracker_serial.calls):>8}次 {len(tracker_concurrent.calls):>8}次")
    print(f"{'API合计耗时':<22} {s_total:>8.1f}s {c_total:>8.1f}s")
    print(f"{'非API开销':<22} {t_serial-s_total:>8.1f}s {t_concurrent-c_total:>8.1f}s")
    if t_concurrent > 0:
        print(f"{'加速比':<22} {t_serial/t_concurrent:>8.1f}x")


if __name__ == "__main__":
    asyncio.run(main())
