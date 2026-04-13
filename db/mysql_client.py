"""
db/mysql_client.py
Thin synchronous MySQL helper (mysql-connector-python).
"""
import mysql.connector
from mysql.connector import pooling
import os

_pool: pooling.MySQLConnectionPool | None = None

_DB_NAME = os.getenv("MYSQL_DB", "arena")

_BASE_CONFIG = {
    "host":       os.getenv("MYSQL_HOST",     "localhost"),
    "port":       int(os.getenv("MYSQL_PORT", "3306")),
    "user":       os.getenv("MYSQL_USER",     "root"),
    "password":   os.getenv("MYSQL_PASSWORD", "password"),
    "autocommit": True,
}


def get_pool() -> pooling.MySQLConnectionPool:
    global _pool
    if _pool is None:
        _pool = pooling.MySQLConnectionPool(
            pool_name="arena_pool",
            pool_size=10,
            **_BASE_CONFIG,
            database=_DB_NAME,
        )
    return _pool


def get_conn():
    return get_pool().get_connection()


# ── DDL ────────────────────────────────────────────────────────────────────────

def init_db():
    """
    FIX 1: The original version called get_conn() → get_pool() which bakes in
    database=_DB_NAME. On a fresh machine that database does not exist yet, the
    pool constructor itself throws "Unknown database 'arena'" before this
    function can issue CREATE DATABASE — so the server refuses to start.

    Fix: open a one-off bootstrap connection (no database specified) to create
    the database first, then let the pool initialise normally.
    """
    # Step 1 — create the database if it doesn't exist yet
    bootstrap = mysql.connector.connect(**_BASE_CONFIG)
    cur = bootstrap.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{_DB_NAME}`")
    cur.close()
    bootstrap.close()

    # Step 2 — now the pool (which specifies the database) is safe to create
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            uid         VARCHAR(20)  PRIMARY KEY,
            name        VARCHAR(255) NOT NULL,
            elo_rating  INT          NOT NULL DEFAULT 1200,
            is_online   BOOLEAN      NOT NULL DEFAULT FALSE
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id          INT AUTO_INCREMENT PRIMARY KEY,
            uid_a       VARCHAR(20) NOT NULL,
            uid_b       VARCHAR(20) NOT NULL,
            winner_uid  VARCHAR(20),
            outcome     ENUM('win','draw','forfeit') NOT NULL,
            played_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (uid_a) REFERENCES users(uid),
            FOREIGN KEY (uid_b) REFERENCES users(uid)
        )
    """)
    cur.close()
    conn.close()


# ── Users ──────────────────────────────────────────────────────────────────────

def upsert_user(uid: str, name: str):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (uid, name) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE name=VALUES(name)",
        (uid, name),
    )
    cur.close()
    conn.close()


def get_user(uid: str) -> dict | None:
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM users WHERE uid=%s", (uid,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row


def set_online(uid: str, online: bool):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("UPDATE users SET is_online=%s WHERE uid=%s", (online, uid))
    cur.close()
    conn.close()


def get_online_users() -> list[dict]:
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT uid, name, elo_rating FROM users WHERE is_online=TRUE")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


def get_leaderboard() -> list[dict]:
    """
    FIX 2: Original query selected only uid, name, elo_rating.
    leaderboard.html checks p.is_online to show online/offline status —
    with the field absent from the JSON every player was shown as "offline".
    Added is_online to the SELECT.
    """
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT uid, name, elo_rating, is_online "
        "FROM users ORDER BY elo_rating DESC"
    )
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows


# ── Elo ────────────────────────────────────────────────────────────────────────

def update_elo(uid_a: str, uid_b: str, outcome: str, is_forfeit: bool = False):
    """
    outcome   : 'a_wins' | 'b_wins' | 'draw'
    is_forfeit: pass True when the win came from an opponent disconnection so
                the match is recorded as 'forfeit' in the matches table.

    FIX 3a: The original signature lacked is_forfeit. ws_manager.py calls
            update_elo(..., is_forfeit=True) for disconnection forfeits — that
            call raised a TypeError crash with the old signature.

    FIX 3b: The original match_outcome logic was:
                match_outcome = "win" if outcome != "draw" else "draw"
            This always wrote "win" for non-draw results, so forfeit
            disconnections were silently recorded as normal wins despite the
            matches table having a dedicated 'forfeit' enum value.

    Both expected-score values are computed from the pre-match ratings before
    either rating is updated (per the spec).
    """
    conn = get_conn()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        "SELECT uid, elo_rating FROM users WHERE uid IN (%s,%s)",
        (uid_a, uid_b),
    )
    rows = {r["uid"]: r["elo_rating"] for r in cur.fetchall()}

    ra, rb = rows[uid_a], rows[uid_b]
    K = 32

    def expected(r_p, r_o):
        return 1 / (1 + 10 ** ((r_o - r_p) / 400))

    # Snapshot both expected values before modifying any rating
    ea = expected(ra, rb)
    eb = expected(rb, ra)

    if outcome == "a_wins":
        sa, sb = 1.0, 0.0
        winner_uid = uid_a
    elif outcome == "b_wins":
        sa, sb = 0.0, 1.0
        winner_uid = uid_b
    else:  # draw
        sa, sb = 0.5, 0.5
        winner_uid = None

    new_ra = round(ra + K * (sa - ea))
    new_rb = round(rb + K * (sb - eb))

    cur.execute("UPDATE users SET elo_rating=%s WHERE uid=%s", (new_ra, uid_a))
    cur.execute("UPDATE users SET elo_rating=%s WHERE uid=%s", (new_rb, uid_b))

    if outcome == "draw":
        match_outcome = "draw"
    elif is_forfeit:
        match_outcome = "forfeit"
    else:
        match_outcome = "win"

    cur.execute(
        "INSERT INTO matches (uid_a, uid_b, winner_uid, outcome) VALUES (%s,%s,%s,%s)",
        (uid_a, uid_b, winner_uid, match_outcome),
    )
    cur.close()
    conn.close()
    return new_ra, new_rb
