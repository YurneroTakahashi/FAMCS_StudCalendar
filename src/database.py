from datetime import datetime

import aiosqlite
import pytz

from config import TIMEZONE

DB_NAME = "studcalendar.db"


async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                course INTEGER,
                group_name TEXT,
                interests TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                text TEXT,
                remind_at TIMESTAMP,
                sent INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_homework_status (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                homework_key TEXT, -- Уникальный ключ: "Группа_Предмет_Срок"
                status TEXT DEFAULT 'pending', -- pending, done, skipped
                comment TEXT DEFAULT '',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, homework_key)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS user_settings (
                user_id INTEGER PRIMARY KEY,
                notifications_enabled INTEGER DEFAULT 1, -- 1=Вкл, 0=Выкл
                digest_time TEXT DEFAULT '08:00',        -- Время утреннего дайджеста
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()


async def add_user(user_id, username, course, group_name):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO users (user_id, username, course, group_name, created_at)
            VALUES (?, ?, ?, ?, ?)
        """,
            (user_id, username, course, group_name, datetime.now()),
        )
        await db.commit()


async def get_user(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return await cursor.fetchone()


async def add_reminder(user_id, text, remind_at):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT INTO reminders (user_id, text, remind_at)
            VALUES (?, ?, ?)
        """,
            (user_id, text, remind_at),
        )
        await db.commit()


async def get_pending_reminders():
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        now = datetime.now(pytz.timezone(TIMEZONE)).strftime('%Y-%m-%d %H:%M:%S')
        cursor = await db.execute(
            """
            SELECT * FROM reminders 
            WHERE remind_at <= ? AND sent = 0
        """,
            (now,),
        )
        return await cursor.fetchall()


async def mark_reminder_sent(reminder_id):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE reminders SET sent = 1 WHERE id = ?", (reminder_id,))
        await db.commit()


async def get_all_users():
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users")
        return await cursor.fetchall()


async def set_homework_status(user_id, homework_key, status, comment=""):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO user_homework_status (user_id, homework_key, status, comment, updated_at)
            VALUES (?, ?, ?, ?, ?)
        """,
            (user_id, homework_key, status, comment, datetime.now()),
        )
        await db.commit()


async def get_homework_status(user_id, homework_key):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT status, comment FROM user_homework_status WHERE user_id = ? AND homework_key = ?",
            (user_id, homework_key),
        )
        return await cursor.fetchone()


async def get_all_homework_statuses(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT homework_key, status, comment FROM user_homework_status WHERE user_id = ?",
            (user_id,),
        )
        return await cursor.fetchall()


async def get_user_settings(user_id):
    async with aiosqlite.connect(DB_NAME) as db:
        db.row_factory = aiosqlite.Row

        cursor = await db.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()

        if row is None:
            await db.execute(
                """
                INSERT INTO user_settings (user_id, notifications_enabled, digest_time)
                VALUES (?, 1, '08:00')
            """,
                (user_id,),
            )
            await db.commit()

            cursor = await db.execute(
                "SELECT * FROM user_settings WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()

        return row


async def update_user_setting(user_id, key, value):
    async with aiosqlite.connect(DB_NAME) as db:
        allowed_keys = ['notifications_enabled', 'digest_time']
        if key not in allowed_keys:
            return False

        await db.execute(
            f"""
            UPDATE user_settings SET {key} = ?, updated_at = ? WHERE user_id = ?
        """,
            (value, datetime.now(), user_id),
        )
        await db.commit()
        return True
