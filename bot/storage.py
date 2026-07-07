import aiosqlite
import json
from dataclasses import dataclass


DB_PATH = "data/bot.db"


@dataclass
class Subscription:
    user_id: int
    url: str
    interval: int
    chat_id: int
    title: str = ""
    last_ids: list = None
    active: bool = True
    db_id: int = 0

    def __post_init__(self):
        if self.last_ids is None:
            self.last_ids = []


async def init_db():
    import os
    os.makedirs("data", exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                chat_id INTEGER NOT NULL,
                url TEXT NOT NULL,
                interval INTEGER NOT NULL DEFAULT 60,
                title TEXT DEFAULT '',
                last_ids TEXT DEFAULT '[]',
                active INTEGER DEFAULT 1
            )
        """)
        await db.commit()


async def add_subscription(sub: Subscription):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO subscriptions (user_id, chat_id, url, interval, title, last_ids, active) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sub.user_id, sub.chat_id, sub.url, sub.interval, sub.title, json.dumps(sub.last_ids), 1)
        )
        await db.commit()


async def get_subscriptions(active_only: bool = True) -> list[Subscription]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if active_only:
            cursor = await db.execute("SELECT * FROM subscriptions WHERE active = 1")
        else:
            cursor = await db.execute("SELECT * FROM subscriptions")
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            sub = Subscription(
                db_id=row["id"],
                user_id=row["user_id"],
                url=row["url"],
                interval=row["interval"],
                chat_id=row["chat_id"],
                title=row["title"],
                last_ids=json.loads(row["last_ids"]) if row["last_ids"] else [],
                active=bool(row["active"]),
            )
            result.append(sub)
        return result


async def update_last_ids(user_id: int, url: str, last_ids: list):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE subscriptions SET last_ids = ? WHERE user_id = ? AND url = ?",
            (json.dumps(last_ids), user_id, url)
        )
        await db.commit()


async def deactivate_by_id(sub_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE subscriptions SET active = 0 WHERE id = ?",
            (sub_id,)
        )
        await db.commit()


async def update_interval(sub_id: int, interval: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE subscriptions SET interval = ? WHERE id = ?",
            (interval, sub_id)
        )
        await db.commit()


async def subscription_exists(user_id: int, url: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT 1 FROM subscriptions WHERE user_id = ? AND url = ? AND active = 1",
            (user_id, url)
        )
        return await cursor.fetchone() is not None


async def get_user_subscriptions(user_id: int) -> list[Subscription]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM subscriptions WHERE user_id = ? AND active = 1", (user_id,)
        )
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            sub = Subscription(
                db_id=row["id"],
                user_id=row["user_id"],
                url=row["url"],
                interval=row["interval"],
                chat_id=row["chat_id"],
                title=row["title"],
                last_ids=json.loads(row["last_ids"]) if row["last_ids"] else [],
                active=bool(row["active"]),
            )
            result.append(sub)
        return result
