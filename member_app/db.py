from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from .config import DB_PATH

_PG_POOL: dict[str, Any] = {}
_PG_LOCK = threading.Lock()
_CFG_LOCK = threading.Lock()
_CFG_CACHE: dict[str, str] = {}
_CFG_LOADED = False


def get_database_url() -> str:
    raw = os.environ.get("MEMBER_DATABASE_URL", "").strip() or os.environ.get("DATABASE_URL", "").strip()
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://") :]
    return raw


def is_postgres() -> bool:
    return bool(get_database_url())


def _qmark_to_pyformat(sql: str) -> str:
    escaped = sql.replace("%", "%%")
    out: list[str] = []
    in_single = False
    for i, ch in enumerate(escaped):
        if ch == "'" and not (i > 0 and escaped[i - 1] == "\\"):
            in_single = not in_single
        if ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


class _PgCursorProxy:
    def __init__(self, cur: Any) -> None:
        self._cur = cur

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self) -> Any:
        return self._cur.fetchone()

    def fetchall(self) -> list[Any]:
        return self._cur.fetchall()


class _PgConn:
    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def execute(self, sql: str, params: Any = None) -> _PgCursorProxy:
        pg_sql = _qmark_to_pyformat(sql)
        cur = self._raw.execute(pg_sql) if params is None else self._raw.execute(pg_sql, tuple(params))
        return _PgCursorProxy(cur)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        self._raw.close()


def _borrow_pg(db_url: str) -> Any:
    import psycopg
    from psycopg.rows import dict_row

    with _PG_LOCK:
        pool = _PG_POOL.get(db_url)
        if pool:
            conn = pool.pop()
            if not getattr(conn, "closed", False):
                try:
                    conn.rollback()
                    return conn
                except Exception:
                    pass
    return psycopg.connect(db_url, row_factory=dict_row)


def _release_pg(db_url: str, conn: Any) -> None:
    if getattr(conn, "closed", False):
        return
    with _PG_LOCK:
        pool = _PG_POOL.setdefault(db_url, [])
        if len(pool) < 6:
            try:
                conn.rollback()
                pool.append(conn)
                return
            except Exception:
                pass
    try:
        conn.close()
    except Exception:
        pass


@contextmanager
def db_conn() -> Iterator[Any]:
    db_url = get_database_url()
    if db_url:
        raw = _borrow_pg(db_url)
        pg = _PgConn(raw)
        try:
            yield pg
            pg.commit()
        except Exception:
            try:
                pg.rollback()
            except Exception:
                pass
            raise
        finally:
            _release_pg(db_url, raw)
        return

    con = sqlite3.connect(DB_PATH, timeout=15.0, check_same_thread=False)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 15000")
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def init_db() -> None:
    db_url = get_database_url()
    if db_url:
        with db_conn() as con:
            _create_schema(con, postgres=True)
            _seed_defaults(con)
    else:
        with db_conn() as con:
            con.execute("PRAGMA journal_mode = WAL")
            _create_schema(con, postgres=False)
            _seed_defaults(con)


def _create_schema(con: Any, postgres: bool) -> None:
    id_col = "SERIAL PRIMARY KEY" if postgres else "INTEGER PRIMARY KEY AUTOINCREMENT"
    byte_col = "BYTEA" if postgres else "BLOB"
    stmts = [
        """
        CREATE TABLE IF NOT EXISTS mc_accounts (
            phone_digits TEXT PRIMARY KEY,
            reg_id INTEGER,
            pass_code TEXT,
            full_name TEXT NOT NULL,
            slab_name TEXT,
            zone TEXT,
            food TEXT,
            home_club TEXT,
            payment_status TEXT DEFAULT 'Pending',
            guest_count INTEGER NOT NULL DEFAULT 1,
            partner_name TEXT,
            partner_food TEXT,
            qr_token TEXT,
            password_hash TEXT NOT NULL,
            bio TEXT,
            instagram_handle TEXT,
            avatar_file TEXT,
            game_pin TEXT,
            points INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_schedule (
            id {id_col},
            day_label TEXT NOT NULL,
            time_range TEXT NOT NULL,
            title TEXT NOT NULL,
            venue TEXT NOT NULL,
            dress_code TEXT,
            description TEXT,
            map_url TEXT,
            category TEXT NOT NULL DEFAULT 'Conference',
            start_at TEXT,
            notify_before_min INTEGER NOT NULL DEFAULT 15,
            pre_notified_at TEXT,
            live_notified_at TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_challenges (
            id {id_col},
            task_key TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            subtitle TEXT NOT NULL,
            icon_name TEXT DEFAULT 'star',
            sort_order INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_member_progress (
            phone_digits TEXT NOT NULL,
            task_key TEXT NOT NULL,
            completed_at TEXT NOT NULL,
            note TEXT,
            PRIMARY KEY (phone_digits, task_key)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_polls (
            id {id_col},
            question TEXT NOT NULL,
            options_json TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_poll_votes (
            poll_id INTEGER NOT NULL,
            phone_digits TEXT NOT NULL,
            option_idx INTEGER NOT NULL,
            voted_at TEXT NOT NULL,
            PRIMARY KEY (poll_id, phone_digits)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_qna (
            id {id_col},
            phone_digits TEXT NOT NULL,
            author_name TEXT NOT NULL,
            author_zone TEXT,
            question TEXT NOT NULL,
            upvotes INTEGER NOT NULL DEFAULT 0,
            is_answered INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_qna_votes (
            qna_id INTEGER NOT NULL,
            phone_digits TEXT NOT NULL,
            PRIMARY KEY (qna_id, phone_digits)
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_memories (
            id {id_col},
            phone_digits TEXT NOT NULL,
            author_name TEXT NOT NULL,
            author_zone TEXT,
            caption TEXT,
            photo_file TEXT,
            likes INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_memory_likes (
            memory_id INTEGER NOT NULL,
            phone_digits TEXT NOT NULL,
            PRIMARY KEY (memory_id, phone_digits)
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_feedback (
            phone_digits TEXT PRIMARY KEY,
            author_name TEXT NOT NULL,
            rating INTEGER NOT NULL,
            favorite_moment TEXT,
            suggestion TEXT,
            submitted_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_sponsors (
            id {id_col},
            name TEXT NOT NULL,
            tier TEXT NOT NULL,
            tagline TEXT,
            offer_text TEXT,
            website_url TEXT,
            logo_file TEXT,
            sort_order INTEGER NOT NULL DEFAULT 0
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_roster_fallback (
            phone_digits TEXT PRIMARY KEY,
            reg_id INTEGER,
            pass_code TEXT,
            full_name TEXT NOT NULL,
            slab_name TEXT,
            zone TEXT,
            food TEXT,
            home_club TEXT,
            payment_status TEXT DEFAULT 'Paid',
            guest_count INTEGER NOT NULL DEFAULT 1,
            partner_name TEXT,
            partner_food TEXT,
            qr_token TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_uploads (
            filename TEXT PRIMARY KEY,
            content_type TEXT NOT NULL,
            data {byte_col} NOT NULL,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_notifications (
            id {id_col},
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Conference',
            link_url TEXT NOT NULL DEFAULT '/schedule',
            schedule_id INTEGER,
            scheduled_for TEXT,
            status TEXT NOT NULL DEFAULT 'scheduled',
            sent_at TEXT,
            push_sent_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_push_subscriptions (
            id {id_col},
            phone_digits TEXT,
            endpoint TEXT UNIQUE NOT NULL,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            device_label TEXT,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_connections (
            id {id_col},
            pair_key TEXT UNIQUE NOT NULL,
            from_phone TEXT NOT NULL,
            from_name TEXT NOT NULL,
            from_zone TEXT,
            to_phone TEXT NOT NULL,
            to_name TEXT NOT NULL,
            to_zone TEXT,
            is_cross_zone INTEGER NOT NULL DEFAULT 0,
            rarity TEXT NOT NULL DEFAULT 'Common',
            points_awarded INTEGER NOT NULL DEFAULT 25,
            created_at TEXT NOT NULL
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS mc_trivia (
            id {id_col},
            question TEXT NOT NULL,
            options_json TEXT NOT NULL,
            correct_idx INTEGER NOT NULL DEFAULT 0,
            points INTEGER NOT NULL DEFAULT 100,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS mc_trivia_answers (
            question_id INTEGER NOT NULL,
            phone_digits TEXT NOT NULL,
            option_idx INTEGER NOT NULL,
            is_correct INTEGER NOT NULL DEFAULT 0,
            points_earned INTEGER NOT NULL DEFAULT 0,
            answered_at TEXT NOT NULL,
            PRIMARY KEY (question_id, phone_digits)
        )
        """,
    ]
    for s in stmts:
        con.execute(s)

    # Idempotent migrations for existing SQLite / Neon Postgres tables
    _ensure_column(con, postgres, "mc_accounts", "game_pin", "TEXT")
    _ensure_column(con, postgres, "mc_accounts", "points", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(con, postgres, "mc_connections", "rarity", "TEXT NOT NULL DEFAULT 'Common'")
    _ensure_column(con, postgres, "mc_schedule", "category", "TEXT NOT NULL DEFAULT 'Conference'")
    _ensure_column(con, postgres, "mc_schedule", "start_at", "TEXT")
    _ensure_column(con, postgres, "mc_schedule", "notify_before_min", "INTEGER NOT NULL DEFAULT 15")
    _ensure_column(con, postgres, "mc_schedule", "pre_notified_at", "TEXT")
    _ensure_column(con, postgres, "mc_schedule", "live_notified_at", "TEXT")


def _ensure_column(con: Any, postgres: bool, table: str, col: str, ddl_type: str) -> None:
    if postgres:
        row = con.execute(
            "SELECT 1 AS ok FROM information_schema.columns WHERE table_name = ? AND column_name = ?",
            (table, col),
        ).fetchone()
        if not row:
            con.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {ddl_type}")
    else:
        cols = {r["name"] for r in con.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_type}")


def _seed_defaults(con: Any) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    defaults = {
        "event_title": "UDAAN : HIGH FIVE",
        "event_subtitle": "Jaisalmer Golden City Conference",
        "event_dates": "Jaisalmer · Rajasthan",
        "photo_vault_url": "",
        "aftermovie_url": "",
        "helpline_phone": "+91 91043 14103",
        "helpline_name": "Parthiv / Registration Desk",
        "jaisalmer_tips": (
            "1. Daytime Desert Sun (~28°C): Carry sunglasses, sunscreen, and comfortable cotton/linen outfits.\n"
            "2. Desert Nights (~12°C): Bring a light shawl or jacket for sunset dunes and bonfire sessions.\n"
            "3. Jain & Regular Dining: Dedicated clearly labeled Jain counters are available at every meal.\n"
            "4. Must-Visit Nearby: Jaisalmer Fort (Sonar Quila), Patwon Ki Haveli, Gadisar Lake & Sam Sand Dunes."
        ),
        "cert_signoff": "Conference Chair & Host Committee · UDAAN : HIGH FIVE",
    }
    for k, v in defaults.items():
        con.execute(
            "INSERT INTO mc_config(key, value) VALUES(?, ?) ON CONFLICT(key) DO NOTHING",
            (k, v),
        )
    con.execute(
        "UPDATE mc_config SET value = ? WHERE key = 'helpline_phone' AND COALESCE(TRIM(value), '') = ''",
        ("+91 91043 14103",),
    )
    con.execute(
        "UPDATE mc_config SET value = ? WHERE key = 'helpline_name' AND value IN ('', 'UDAAN Hospitality Desk')",
        ("Parthiv / Registration Desk",),
    )

    if con.execute("SELECT COUNT(*) AS n FROM mc_schedule").fetchone()["n"] == 0:
        seed_sched = [
            ("Day 1", "12:30 PM – 02:30 PM", "Check-In, Welcome Kit & Lunch", "Main Courtyard & Dining", "Travel Casual / Comfort", "Collect your welcome kit, verify your badge & enjoy Regular / Jain lunch counters.", "", "Travel", "", 15, 1),
            ("Day 1", "03:30 PM – 04:45 PM", "Conference Opening & BoD Presidents Meet", "Heritage Hall", "Smart Club Casual", "Important conference briefing, club introductions & zone grouping.", "", "Meeting", "", 15, 2),
            ("Day 1", "05:00 PM – 07:30 PM", "Golden Hour Dunes Sundowner & Folk Show", "Desert Dunes Arena", "Desert White & Gold", "Sunset Manganiyar & Kalbeliya folk performances followed by Golden Hour photos.", "", "Gala", "", 15, 3),
            ("Day 1", "08:30 PM – 11:30 PM", "Starlight Bonfire, Acoustic Jam & Gala Dinner", "Heritage Lawn", "Warm Festive / Shawl", "Music under the stars, Zone fellowship & High-Five Challenge kick-off.", "", "Gala", "", 15, 4),
            ("Day 2", "09:30 AM – 01:00 PM", "Main Conference Session, Keynotes & Live Polls", "Grand Ballroom", "Smart Club Casual", "Interactive keynote talks, audience voting on Stage & Sponsor booth showcase.", "", "Conference", "", 15, 5),
            ("Day 2", "01:00 PM – 03:30 PM", "Awards, Lucky Draw & Alumni Finale", "Grand Ballroom", "Royal Heritage", "High-Five Challenge prize draw, Zone champion shoutout & finale group photo.", "", "Conference", "", 15, 6),
        ]
        for row in seed_sched:
            con.execute(
                """
                INSERT INTO mc_schedule(day_label, time_range, title, venue, dress_code, description, map_url, category, start_at, notify_before_min, sort_order)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )

    # Replace legacy self-check placeholder tasks (if present without real connect milestones) cleanly
    has_old_keys = con.execute("SELECT 1 FROM mc_challenges WHERE task_key IN ('golden_hour', 'sponsor_love') LIMIT 1").fetchone()
    if has_old_keys:
        con.execute("DELETE FROM mc_challenges WHERE task_key IN ('zone_highfive', 'golden_hour', 'og_couple_spot', 'sponsor_love')")

    real_milestones = [
        ("connect_1", "First Catch!", "Catch your first fellow delegate on the UDAAN Radar.", "users", 1),
        ("cross_zone", "Zone Jumper (Rare)", "Catch someone from a different Zone via Catch PIN.", "sparkles", 2),
        ("catch_3", "Squad Hunter", "Catch at least 3 real delegates face-to-face.", "zap", 3),
        ("stage_vote", "Stage & Explore", "Cast a live Stage Poll vote or unlock Explore spots.", "mic", 4),
        ("memory_wall", "Selfie Frame Drop", "Post a framed selfie or snapshot on the Live Photo Wall.", "camera", 5),
    ]
    con.execute("DELETE FROM mc_challenges WHERE task_key = 'trivia_play'")
    for tk, title, sub, ico, sorder in real_milestones:
        con.execute(
            """
            INSERT INTO mc_challenges(task_key, title, subtitle, icon_name, sort_order)
            VALUES(?, ?, ?, ?, ?)
            ON CONFLICT(task_key) DO UPDATE SET
                title = excluded.title,
                subtitle = excluded.subtitle,
                icon_name = excluded.icon_name,
                sort_order = excluded.sort_order
            """,
            (tk, title, sub, ico, sorder),
        )

    if con.execute("SELECT COUNT(*) AS n FROM mc_trivia").fetchone()["n"] == 0:
        seed_trivia = [
            ("Why is Jaisalmer famously nicknamed the 'Golden City' of India?", ["Yellow sandstone fort & havelis glow gold in sunlight", "Gold mines beneath Thar desert", "Roof tiles painted in gold leaf", "Golden lotus lakes"], 0, 100),
            ("What does our conference theme 'UDAAN : HIGH FIVE' celebrate?", ["Five years / five pillars of fellowship, leadership & impact", "A 5-day desert marathon", "500km camel race", "Five movie screenings"], 0, 100),
            ("Which living UNESCO heritage fort overlooks Jaisalmer town?", ["Sonar Quila (Jaisalmer Fort)", "Mehrangarh Fort", "Amber Fort", "Chittorgarh Fort"], 0, 100),
            ("How many bonus points does a Cross-Zone High-Five PIN connect earn in our app?", ["40 points (Double points!)", "5 points", "10 points", "Zero points"], 0, 100),
        ]
        for q_txt, opts, corr, pts in seed_trivia:
            con.execute(
                "INSERT INTO mc_trivia(question, options_json, correct_idx, points, is_active, created_at) VALUES(?, ?, ?, ?, 1, ?)",
                (q_txt, json.dumps(opts), corr, pts, now),
            )

    if con.execute("SELECT COUNT(*) AS n FROM mc_polls").fetchone()["n"] == 0:
        con.execute(
            "INSERT INTO mc_polls(question, options_json, is_active, created_at) VALUES(?, ?, 1, ?)",
            (
                "Which UDAAN : HIGH FIVE moment are you most hyped for?",
                json.dumps(["Golden Hour Folk Night", "Bonfire & DJ", "HIGH FIVE Zone Games", "Jain & Marwari Feast"]),
                now,
            ),
        )
        con.execute(
            "INSERT INTO mc_polls(question, options_json, is_active, created_at) VALUES(?, ?, 1, ?)",
            (
                "Which Zone brings the loudest energy to Jaisalmer?",
                json.dumps(["Zone 1", "Zone 2", "Zone 3", "All Zones Tied!"]),
                now,
            ),
        )


def get_cfg(key: str, default: str = "") -> str:
    global _CFG_LOADED
    with _CFG_LOCK:
        if _CFG_LOADED and key in _CFG_CACHE:
            return _CFG_CACHE[key]
    with db_conn() as con:
        rows = con.execute("SELECT key, value FROM mc_config").fetchall()
    with _CFG_LOCK:
        _CFG_CACHE.clear()
        for r in rows:
            _CFG_CACHE[str(r["key"])] = str(r["value"])
        _CFG_LOADED = True
        return _CFG_CACHE.get(key, default)


def get_all_cfg() -> dict[str, str]:
    get_cfg("event_title")
    with _CFG_LOCK:
        return dict(_CFG_CACHE)


def set_cfg(key: str, value: str) -> None:
    global _CFG_LOADED
    with db_conn() as con:
        con.execute(
            "INSERT INTO mc_config(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
    with _CFG_LOCK:
        _CFG_CACHE.clear()
        _CFG_LOADED = False
