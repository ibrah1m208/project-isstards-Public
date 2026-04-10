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
    "host":     os.getenv("MYSQL_HOST",     "localhost"),
    "port":     int(os.getenv("MYSQL_PORT", "3306")),
    "user":     os.getenv("MYSQL_USER",     "root"),
    "password": os.getenv("MYSQL_PASSWORD", "password"),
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
    Create the database (if it doesn't exist yet) and then create tables.

    BUG FIX: The original code called get_conn() → get_pool() which already
    bakes in `database="arena"`.  On a fresh machine that database doesn't
    exist yet, so the pool constructor itself throws "Unknown database 'arena'"
    before init_db can issue the CREATE DATABASE statement.
    We now bootstrap a one-off no-database connection first.
    """
    # Step 1: connect without specifying a database and create it if needed
    bootstrap_conn = mysql.connector.connect(**_BASE_CONFIG)
    bootstrap_cur = bootstrap_conn.cursor()
    bootstrap_cur.execute(f"CREATE DATABASE IF NOT EXISTS `{_DB_NAME}`")
    bootstrap_cur.close()
    bootstrap_conn.close()

    # Step 2: now the pool (which specifies the database) can be created safely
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
    BUG FIX: original query omitted is_online, so leaderboard.html always
    showed every player as 'offline'.  Added is_online to the SELECT.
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
    is_forfeit: True when the win was awarded due to disconnection.
                Records 'forfeit' in the matches table instead of 'win'.

    BUG FIX: original code always wrote match_outcome="win" for any non-draw
    result, so forfeit disconnections were silently recorded as normal wins
    despite the matches table having a 'forfeit' enum value.

    Uses each player's rating at the START of the match (snapshot) — both
    expected-score values are computed before either rating is modified.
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

    # Snapshot both expected values before updating anything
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

    # Correctly distinguish normal wins from forfeits
    if outcome == "draw":
        match_outcome = "draw"
    elif is_forfeit:
        match_outcome = "forfeit"
    else:
        match_outcome = "win"

    cur.execute(
        "INSERT INTO matches (uid_a, uid_b, winner_uid, outcome) "
        "VALUES (%s,%s,%s,%s)",
        (uid_a, uid_b, winner_uid, match_outcome),
    )
    cur.close()
    conn.close()
    return new_ra, new_rb
