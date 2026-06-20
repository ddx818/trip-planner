"""对比测试: 硬编码 hotel_food_node vs Agent 版 hotel_food_agent_node

精确追踪每次 subprocess mttravel 调用，统计成功/失败率和耗时。

运行方式:
  cd backend
  python test_hotel_food_compare.py
"""
import asyncio
import time
import os
import sys
import subprocess as _subprocess

from dotenv import load_dotenv
load_dotenv()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.models.schemas import TripRequest
from app.services.llm_service import get_llm
from app.agents.trip_state import TripState


# ===== 通过拦截 subprocess.run 追踪所有 mttravel 调用 =====

_original_subprocess_run = _subprocess.run
_tracker = None  # 当前活跃的 tracker


class CallTracker:
    def __init__(self, label: str):
        self.label = label
        self.calls = []

    def record(self, cmd: str, ok: bool, dur: float, err: str = ""):
        self.calls.append({"cmd": cmd, "ok": ok, "dur": dur, "err": err})

    def print_summary(self):
        total = len(self.calls)
        ok = sum(1 for c in self.calls if c["ok"])
        fail = total - ok
        total_dur = sum(c["dur"] for c in self.calls)
        print(f"\n{'='*60}")
        print(f"[{self.label}] 调用明细")
        print(f"  总次数: {total}  |  成功: {ok}  |  失败: {fail}  |  mttravel合计: {total_dur:.1f}s")
        for i, c in enumerate(self.calls):
            tag = "OK" if c["ok"] else "FAIL"
            print(f"  [{i+1}] {c['dur']:.1f}s {tag}  {c['cmd'][:120]}")
            if c["err"]:
                print(f"       错误: {c['err'][:100]}")


def _traced_subprocess_run(cmd, **kwargs):
    """拦截 subprocess.run, 记录所有 mttravel 调用"""
    global _tracker
    cmd_str = cmd if isinstance(cmd, str) else " ".join(cmd)
    is_mttravel = "mttravel" in cmd_str

    if is_mttravel and _tracker is not None:
        t0 = time.time()
        try:
            result = _original_subprocess_run(cmd, **kwargs)
            dur = time.time() - t0
            ok = (result.returncode == 0)
            err = result.stderr[:100] if not ok and result.stderr else ""
            _tracker.record(cmd_str, ok, dur, err)
            return result
        except Exception as e:
            dur = time.time() - t0
            _tracker.record(cmd_str, False, dur, str(e))
            raise
    else:
        return _original_subprocess_run(cmd, **kwargs)


def enable_tracing(tracker: CallTracker):
    global _tracker
    _tracker = tracker
    _subprocess.run = _traced_subprocess_run


def disable_tracing():
    global _tracker
    _tracker = None
    _subprocess.run = _original_subprocess_run


# ===== 测试数据 =====

def build_mock_state() -> TripState:
    request = TripRequest(
        city="北京",
        start_date="2026-05-20",
        end_date="2026-05-21",
        travel_days=2,
        transportation="公共交通",
        accommodation="经济型酒店",
        preferences=["历史文化", "美食"],
        free_text_input="",
        visited_filter="none",
    )
    model = get_llm()
    daily_plans = [
        {
            "date": "2026-05-20", "day_index": 0,
            "attractions": [
                {"name": "故宫", "address": "北京市东城区景山前街4号",
                 "location": {"longitude": 116.397, "latitude": 39.916}},
                {"name": "天安门广场", "address": "北京市东城区长安街",
                 "location": {"longitude": 116.391, "latitude": 39.906}},
            ],
        },
        {
            "date": "2026-05-21", "day_index": 1,
            "attractions": [
                {"name": "颐和园", "address": "北京市海淀区新建宫门路19号",
                 "location": {"longitude": 116.275, "latitude": 39.992}},
                {"name": "圆明园", "address": "北京市海淀区清华西路28号",
                 "location": {"longitude": 116.304, "latitude": 40.008}},
            ],
        },
    ]
    return {
        "model": model, "tools": [], "request": request,
        "attractions_result": "故宫、天安门广场、颐和园、圆明园",
        "weather_result": "", "daily_plans": daily_plans,
        "review_result": "PASS", "review_round": 0,
        "recalled_plan_context": "", "recalled_hotel_context": "",
        "hotel_food_result": "", "trip_plan": None, "error": "",
    }


# ===== 测试1: Agent 版本 =====

async def test_agent(state: TripState, tracker: CallTracker):
    from app.agents import trip_planner_agent as agent_mod

    enable_tracing(tracker)
    try:
        print(f"\n{'='*60}")
        print("[测试1] Agent hotel_food_agent_node (SKILL.md + run_command)")
        print("=" * 60)

        t0 = time.time()
        result = await agent_mod.hotel_food_agent_node(state)
        elapsed = time.time() - t0

        output = result.get("hotel_food_result", "")
        print(f"\n总耗时: {elapsed:.1f}s  |  输出: {len(output)} 字符")

        # 打印 agent 的实际输出，去掉原始 prompt 回显
        print(f"\n--- Agent 最终输出 ---")
        print(output[:1500])
    finally:
        disable_tracing()

    return elapsed, result.get("hotel_food_result", "")


# ===== 测试2: 硬编码版本 =====

async def test_hardcoded(state: TripState, tracker: CallTracker):
    from app.agents import trip_planner_agent as agent_mod

    enable_tracing(tracker)
    try:
        print(f"\n{'='*60}")
        print("[测试2] 硬编码 hotel_food_node (asyncio.gather 并发)")
        print("=" * 60)

        t0 = time.time()
        result = await agent_mod.hotel_food_node(state)
        elapsed = time.time() - t0

        print(f"\n总耗时: {elapsed:.1f}s  |  输出: {len(result.get('hotel_food_result',''))} 字符")
    finally:
        disable_tracing()

    return elapsed, result.get("hotel_food_result", "")


# ===== 主流程 =====

async def main():
    print("=" * 60)
    print("酒店餐饮节点对比测试 — Agent 先跑, 硬编码后跑")
    print("=" * 60)
    print("城市: 北京 | 天数: 2 | 景点: 故宫/天安门/颐和园/圆明园")

    state = build_mock_state()

    tracker_agent = CallTracker("Agent 版")
    tracker_hard = CallTracker("硬编码版")

    # Agent 先
    t_agent, out_agent = await test_agent(state, tracker_agent)

    # 硬编码后
    t_hard, out_hard = await test_hardcoded(state, tracker_hard)

    # 精确结果
    tracker_agent.print_summary()
    tracker_hard.print_summary()

    # 最终对比
    a_ok = sum(1 for c in tracker_agent.calls if c["ok"])
    a_fail = len(tracker_agent.calls) - a_ok
    a_mt = sum(c["dur"] for c in tracker_agent.calls)
    h_ok = sum(1 for c in tracker_hard.calls if c["ok"])
    h_fail = len(tracker_hard.calls) - h_ok
    h_mt = sum(c["dur"] for c in tracker_hard.calls)
    llm_time = t_agent - a_mt

    print(f"\n{'='*60}")
    print("最终对比")
    print("=" * 60)
    print(f"{'指标':<22} {'Agent版':>10} {'硬编码版':>10}")
    print("-" * 42)
    print(f"{'总耗时':<22} {t_agent:>8.1f}s {t_hard:>8.1f}s")
    print(f"{'mttravel调用次数':<22} {len(tracker_agent.calls):>8}次 {len(tracker_hard.calls):>8}次")
    print(f"{'成功':<22} {a_ok:>8}次 {h_ok:>8}次")
    print(f"{'失败':<22} {a_fail:>8}次 {h_fail:>8}次")
    print(f"{'mttravel合计耗时':<22} {a_mt:>8.1f}s {h_mt:>8.1f}s")
    print(f"{'LLM推理+其他':<22} {llm_time:>8.1f}s {'—':>10}")
    print(f"{'输出字符数':<22} {len(out_agent):>8} {len(out_hard):>8}")


if __name__ == "__main__":
    asyncio.run(main())
