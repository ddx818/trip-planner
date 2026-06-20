"""记忆服务 - SQLite 持久化: 景点记录 + 酒店/餐饮评分 + 审查教训 + 历史行程"""
import asyncio
import sqlite3
import json
import logging
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


class MemoryService:
    """轻量级 SQLite 记忆服务

    六张表:
      visited_attractions    — 已去过的景点
      hotel_ratings          — 酒店评分 (0-5低优先/6-8普通/9-10高优先)
      restaurant_ratings     — 餐饮评分 (同上)
      review_lessons         — 审查教训 (注入 daily_planner)
      trip_history           — 历史行程 (加 status 字段)
      plan_events            — 规划事件 (started/completed/failed/timeout)
    """

    def __init__(self, db_path: str = None):
        if db_path is None:
            db_dir = Path(__file__).parent.parent.parent / "data"
            db_dir.mkdir(parents=True, exist_ok=True)
            db_path = str(db_dir / "memory.db")
        self.db_path = db_path
        self._conn_lock = asyncio.Lock()

    @contextmanager
    def get_conn(self):
        """获取数据库连接(上下文管理器,自动提交/关闭)"""
        conn = sqlite3.connect(self.db_path)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=10000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    async def init_db(self):
        """建表(幂等)"""
        try:
            with self.get_conn() as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS visited_attractions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        city TEXT NOT NULL,
                        attraction_name TEXT NOT NULL,
                        visited_at TEXT NOT NULL,
                        UNIQUE(city, attraction_name)
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS hotel_ratings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        city TEXT NOT NULL,
                        hotel_name TEXT NOT NULL,
                        score INTEGER NOT NULL DEFAULT 7,
                        context_attraction TEXT,
                        rated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS restaurant_ratings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        city TEXT NOT NULL,
                        restaurant_name TEXT NOT NULL,
                        score INTEGER NOT NULL DEFAULT 7,
                        context_attraction TEXT,
                        rated_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS review_lessons (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        city TEXT NOT NULL,
                        pattern TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS trip_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        city TEXT NOT NULL,
                        travel_days INTEGER NOT NULL,
                        preferences TEXT,
                        plan_json TEXT NOT NULL,
                        status TEXT DEFAULT 'planned',
                        created_at TEXT NOT NULL
                    )
                """)
                # 添加索引
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_trip_history_city
                    ON trip_history(city)
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_trip_history_status
                    ON trip_history(status)
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS plan_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL,
                        city TEXT NOT NULL,
                        travel_days INTEGER,
                        duration_seconds REAL,
                        error_message TEXT,
                        created_at TEXT NOT NULL DEFAULT (datetime('now'))
                    )
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_plan_events_type
                    ON plan_events(event_type)
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_plan_events_created
                    ON plan_events(created_at)
                """)
            logger.info("记忆数据库初始化成功: %s", self.db_path)
        except Exception as e:
            logger.error("记忆数据库初始化失败: %s", e)
            raise RuntimeError(f"SQLite 数据库初始化失败: {e}") from e

    # ===== visited_attractions =====

    def add_visited(self, city: str, attraction_name: str):
        with self.get_conn() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO visited_attractions (city, attraction_name, visited_at) VALUES (?, ?, ?)",
                (city, attraction_name, datetime.now().isoformat())
            )

    def get_visited(self, city: str) -> list:
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT attraction_name FROM visited_attractions WHERE city = ?", (city,)
            ).fetchall()
        return [r[0] for r in rows]

    # ===== hotel_ratings =====

    def upsert_hotel_rating(self, city: str, hotel_name: str, score: int, context_attraction: str = None):
        with self.get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM hotel_ratings WHERE city = ? AND hotel_name = ?",
                (city, hotel_name)
            ).fetchone()
            now = datetime.now().isoformat()
            if existing:
                conn.execute(
                    "UPDATE hotel_ratings SET score = ?, context_attraction = ?, rated_at = ? WHERE id = ?",
                    (score, context_attraction, now, existing[0])
                )
            else:
                conn.execute(
                    "INSERT INTO hotel_ratings (city, hotel_name, score, context_attraction, rated_at) VALUES (?, ?, ?, ?, ?)",
                    (city, hotel_name, score, context_attraction, now)
                )

    def get_hotel_ratings_grouped(self, city: str) -> dict:
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT hotel_name, score, context_attraction FROM hotel_ratings WHERE city = ? ORDER BY rated_at DESC",
                (city,)
            ).fetchall()

        high, normal, low = [], [], []
        for r in rows:
            entry = f"{r[0]}" + (f" (附近: {r[2]})" if r[2] else "")
            if r[1] >= 9:
                high.append(entry)
            elif r[1] >= 6:
                normal.append(entry)
            else:
                low.append(entry)

        return {"high": high, "normal": normal, "low": low}

    # ===== restaurant_ratings =====

    def upsert_restaurant_rating(self, city: str, restaurant_name: str, score: int, context_attraction: str = None):
        with self.get_conn() as conn:
            existing = conn.execute(
                "SELECT id FROM restaurant_ratings WHERE city = ? AND restaurant_name = ?",
                (city, restaurant_name)
            ).fetchone()
            now = datetime.now().isoformat()
            if existing:
                conn.execute(
                    "UPDATE restaurant_ratings SET score = ?, context_attraction = ?, rated_at = ? WHERE id = ?",
                    (score, context_attraction, now, existing[0])
                )
            else:
                conn.execute(
                    "INSERT INTO restaurant_ratings (city, restaurant_name, score, context_attraction, rated_at) VALUES (?, ?, ?, ?, ?)",
                    (city, restaurant_name, score, context_attraction, now)
                )

    def get_restaurant_ratings_grouped(self, city: str) -> dict:
        with self.get_conn() as conn:
            rows = conn.execute(
                "SELECT restaurant_name, score, context_attraction FROM restaurant_ratings WHERE city = ? ORDER BY rated_at DESC",
                (city,)
            ).fetchall()

        high, normal, low = [], [], []
        for r in rows:
            entry = f"{r[0]}" + (f" (附近: {r[2]})" if r[2] else "")
            if r[1] >= 9:
                high.append(entry)
            elif r[1] >= 6:
                normal.append(entry)
            else:
                low.append(entry)

        return {"high": high, "normal": normal, "low": low}

    # ===== review_lessons =====

    def save_lesson(self, city: str, pattern: str, reason: str):
        with self.get_conn() as conn:
            conn.execute(
                "INSERT INTO review_lessons (city, pattern, reason, created_at) VALUES (?, ?, ?, ?)",
                (city, pattern, reason, datetime.now().isoformat())
            )

    def get_lessons(self, city: str = None, limit: int = 5) -> list:
        with self.get_conn() as conn:
            if city:
                rows = conn.execute(
                    "SELECT pattern, reason FROM review_lessons WHERE city = ? ORDER BY created_at DESC LIMIT ?",
                    (city, limit)
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT pattern, reason FROM review_lessons ORDER BY created_at DESC LIMIT ?",
                    (limit,)
                ).fetchall()
        return [{"pattern": r[0], "reason": r[1]} for r in rows]

    # ===== trip_history =====

    def save_trip(self, city: str, travel_days: int, preferences: list, plan_json: str, status: str = "planned") -> int:
        try:
            with self.get_conn() as conn:
                cursor = conn.execute(
                    "INSERT INTO trip_history (city, travel_days, preferences, plan_json, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (city, travel_days, json.dumps(preferences), plan_json, status, datetime.now().isoformat())
                )
                trip_id = cursor.lastrowid
            return trip_id
        except Exception as e:
            logger.error("保存行程失败 (city=%s, days=%s): %s", city, travel_days, e)
            raise RuntimeError(f"保存行程到数据库失败: {e}") from e

    def get_trip_history(self, city: str = None, status: str = None, limit: int = 10) -> list:
        with self.get_conn() as conn:
            query = "SELECT id, city, travel_days, preferences, plan_json, status, created_at FROM trip_history WHERE 1=1"
            params = []
            if city:
                query += " AND city = ?"
                params.append(city)
            if status:
                query += " AND status = ?"
                params.append(status)
            query += " ORDER BY created_at DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(query, params).fetchall()

        results = []
        for row in rows:
            results.append({
                "id": row[0],
                "city": row[1],
                "travel_days": row[2],
                "preferences": json.loads(row[3]) if row[3] else [],
                "plan": json.loads(row[4]) if row[4] else {},
                "status": row[5],
                "created_at": row[6]
            })
        return results

    def update_trip_status(self, trip_id: int, status: str):
        with self.get_conn() as conn:
            conn.execute("UPDATE trip_history SET status = ? WHERE id = ?", (status, trip_id))

    # ===== plan_events =====

    def record_plan_event(
        self, event_type: str, city: str, travel_days: int = None,
        duration_seconds: float = None, error_message: str = None
    ):
        with self.get_conn() as conn:
            conn.execute(
                """INSERT INTO plan_events (event_type, city, travel_days, duration_seconds, error_message, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (event_type, city, travel_days, duration_seconds, error_message, datetime.now().isoformat())
            )

    def get_plan_stats(self, days: int = 30) -> dict:
        """返回规划质量统计数据"""
        with self.get_conn() as conn:
            # 规划完成率
            total = conn.execute(
                "SELECT COUNT(*) FROM plan_events WHERE event_type = 'started'"
            ).fetchone()[0]
            completed = conn.execute(
                "SELECT COUNT(*) FROM plan_events WHERE event_type = 'completed'"
            ).fetchone()[0]
            failed = conn.execute(
                "SELECT COUNT(*) FROM plan_events WHERE event_type IN ('failed', 'timeout')"
            ).fetchone()[0]

            # 审查驳回率 (最近30天)
            lesson_count = conn.execute(
                "SELECT COUNT(*) FROM review_lessons"
            ).fetchone()[0]
            reject_rate = round(lesson_count / max(completed, 1), 2)

            # 平均评分
            hotel_avg = conn.execute(
                "SELECT AVG(score) FROM hotel_ratings"
            ).fetchone()[0]
            rest_avg = conn.execute(
                "SELECT AVG(score) FROM restaurant_ratings"
            ).fetchone()[0]

            # 评分覆盖率
            rated_trips = conn.execute(
                "SELECT COUNT(*) FROM trip_history WHERE status = 'rated'"
            ).fetchone()[0]
            total_trips = conn.execute(
                "SELECT COUNT(*) FROM trip_history"
            ).fetchone()[0]
            rated_ratio = round(rated_trips / max(total_trips, 1), 2)

            # 平均耗时
            avg_duration = conn.execute(
                "SELECT AVG(duration_seconds) FROM plan_events WHERE event_type = 'completed'"
            ).fetchone()[0]

            # 近30天规划数
            from datetime import timedelta
            cutoff = (datetime.now() - timedelta(days=days)).isoformat() if days > 0 else None
            recent_plans = 0
            if cutoff:
                recent_plans = conn.execute(
                    "SELECT COUNT(*) FROM plan_events WHERE event_type = 'completed' AND created_at >= ?",
                    (cutoff,)
                ).fetchone()[0]

        return {
            "total_started": total or 0,
            "total_completed": completed or 0,
            "total_failed": failed or 0,
            "completion_rate": round(completed / max(total, 1), 2) if total else 0,
            "review_reject_rate": reject_rate,
            "avg_hotel_score": round(hotel_avg, 1) if hotel_avg else 0,
            "avg_restaurant_score": round(rest_avg, 1) if rest_avg else 0,
            "rated_trips": rated_trips or 0,
            "total_trips": total_trips or 0,
            "rated_ratio": rated_ratio,
            "avg_duration_seconds": round(avg_duration, 1) if avg_duration else 0,
            "recent_completed_plans": recent_plans,
        }

    # ===== handle feedback =====

    def process_feedback(self, city: str, ratings: list) -> int:
        try:
            count = 0
            for item in ratings:
                rtype = item.get("type", "")
                name = item.get("name", "")
                score = item.get("score", 7)
                ctx = item.get("context_attraction")

                if rtype == "hotel":
                    self.upsert_hotel_rating(city, name, score, ctx)
                    count += 1
                elif rtype == "restaurant":
                    self.upsert_restaurant_rating(city, name, score, ctx)
                    count += 1
            return count
        except Exception as e:
            logger.error("处理反馈失败 (city=%s, items=%d): %s", city, len(ratings), e)
            raise RuntimeError(f"处理反馈失败: {e}") from e

    # ===== 汇总召回 (分流) =====

    def recall_plan_context(self, city: str, visited_filter: str = "none") -> str:
        parts = []

        lessons = self.get_lessons(city, limit=3)
        if lessons:
            lines = [f"  - {l['pattern']}: {l['reason']}" for l in lessons]
            parts.append("## 审查教训\n" + "\n".join(lines))

        if visited_filter != "none":
            visited = self.get_visited(city)
            if visited:
                parts.append(f"## 用户已去过景点\n  {', '.join(visited)}")
                if visited_filter == "filter":
                    parts.append("  请避免安排以上景点")
                elif visited_filter == "random":
                    parts.append("  请随机保留部分, 其余避免安排")

        return "\n\n".join(parts) if parts else ""

    def recall_hotel_context(self, city: str) -> str:
        parts = []

        hotel_groups = self.get_hotel_ratings_grouped(city)
        if hotel_groups["high"]:
            parts.append("## 优先推荐酒店 (9-10分)\n  " + "\n  ".join(hotel_groups["high"]))
        if hotel_groups["low"]:
            parts.append("## 避免推荐酒店 (0-5分)\n  " + "\n  ".join(hotel_groups["low"]))
        if hotel_groups["normal"]:
            parts.append("## 可选推荐酒店 (6-8分)\n  " + "\n  ".join(hotel_groups["normal"]))

        rest_groups = self.get_restaurant_ratings_grouped(city)
        if rest_groups["high"]:
            parts.append("## 优先推荐餐厅 (9-10分)\n  " + "\n  ".join(rest_groups["high"]))
        if rest_groups["low"]:
            parts.append("## 避免推荐餐厅 (0-5分)\n  " + "\n  ".join(rest_groups["low"]))
        if rest_groups["normal"]:
            parts.append("## 可选推荐餐厅 (6-8分)\n  " + "\n  ".join(rest_groups["normal"]))

        return "\n\n".join(parts) if parts else ""


# 全局单例
_memory_service: MemoryService | None = None
_memory_lock = asyncio.Lock()


async def get_memory_service() -> MemoryService:
    """获取 MemoryService 实例(异步单例, 无竞态)"""
    global _memory_service

    if _memory_service is not None:
        return _memory_service

    async with _memory_lock:
        if _memory_service is not None:
            return _memory_service
        _memory_service = MemoryService()
        await _memory_service.init_db()
        logger.info("MemoryService 单例创建完成")

    return _memory_service
