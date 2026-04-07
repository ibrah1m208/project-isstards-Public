#!/usr/bin/env python3
"""
scraper.py  –  Phase 1: The Polyglot Harvester
Reads batch_data.csv, scrapes profile images, and populates MySQL + MongoDB.

Usage:
    uv run python scraper.py
    # or with env overrides:
    MYSQL_HOST=localhost MONGO_URI=mongodb://localhost:27017 uv run python scraper.py
"""

import asyncio
import base64
import csv
import os
import sys
import time

import requests
from motor.motor_asyncio import AsyncIOMotorClient

# ── MySQL (sync) ───────────────────────────────────────────────────────────────
import mysql.connector

MYSQL_CONFIG = {
    "host": os.getenv("MYSQL_HOST", "localhost"),
    "port": int(os.getenv("MYSQL_PORT", "3306")),
    "user": os.getenv("MYSQL_USER", "root"),
    "password": os.getenv("MYSQL_PASSWORD", "password"),
    "database": os.getenv("MYSQL_DB", "arena"),
    "autocommit": True,
}

MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB  = os.getenv("MONGO_DB",  "arena_images")

BATCH_CSV = os.getenv("BATCH_CSV", "batch_data.csv")
REQUEST_TIMEOUT = 10  # seconds


# ── MySQL bootstrap ────────────────────────────────────────────────────────────

def init_mysql():
    # First connect without db to create it if needed
    cfg_no_db = {k: v for k, v in MYSQL_CONFIG.items() if k != "database"}
    conn = mysql.connector.connect(**cfg_no_db)
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{MYSQL_CONFIG['database']}`")
    cur.close()
    conn.close()

    conn = mysql.connector.connect(**MYSQL_CONFIG)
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
    print("[MySQL] Schema initialised.")


def mysql_upsert_user(conn, uid: str, name: str):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO users (uid, name) VALUES (%s, %s) "
        "ON DUPLICATE KEY UPDATE name=VALUES(name)",
        (uid, name),
    )
    cur.close()


# ── Async MongoDB ──────────────────────────────────────────────────────────────

async def mongo_upsert_image(col, uid: str, image_bytes: bytes):
    b64 = base64.b64encode(image_bytes).decode()
    await col.update_one(
        {"uid": uid},
        {"$set": {"uid": uid, "image": b64}},
        upsert=True,
    )


# ── Main pipeline ──────────────────────────────────────────────────────────────

async def run():
    init_mysql()

    mongo_client = AsyncIOMotorClient(MONGO_URI)
    col = mongo_client[MONGO_DB]["profile_images"]

    mysql_conn = mysql.connector.connect(**MYSQL_CONFIG)

    ok_count = 0
    fail_count = 0

    with open(BATCH_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    total = len(rows)
    print(f"[Scraper] Processing {total} students…\n")

    for i, row in enumerate(rows, 1):
        uid  = row["uid"].strip()
        name = row["name"].strip()
        base_url = row["website_url"].strip()

        # Normalise URL scheme
        if not base_url.startswith("http"):
            base_url = "https://" + base_url

        img_url = f"{base_url}/images/pfp.jpg"
        prefix  = f"[{i:>3}/{total}] {uid} ({name})"

        try:
            resp = requests.get(img_url, timeout=REQUEST_TIMEOUT)

            if resp.status_code == 404:
                print(f"{prefix}  →  404 Not Found – skipped")
                fail_count += 1
                continue

            resp.raise_for_status()
            image_bytes = resp.content

            if len(image_bytes) < 100:
                print(f"{prefix}  →  image too small ({len(image_bytes)} B) – skipped")
                fail_count += 1
                continue

            # Persist to both stores concurrently
            mysql_upsert_user(mysql_conn, uid, name)
            await mongo_upsert_image(col, uid, image_bytes)

            print(f"{prefix}  →  OK  ({len(image_bytes):,} B)")
            ok_count += 1

        except requests.exceptions.Timeout:
            print(f"{prefix}  →  TIMEOUT – skipped")
            fail_count += 1
        except requests.exceptions.ConnectionError as e:
            print(f"{prefix}  →  CONNECTION ERROR: {e} – skipped")
            fail_count += 1
        except requests.exceptions.HTTPError as e:
            print(f"{prefix}  →  HTTP {e.response.status_code} – skipped")
            fail_count += 1
        except Exception as e:
            print(f"{prefix}  →  UNEXPECTED ERROR: {e} – skipped")
            fail_count += 1

        # Small rate-limit courtesy pause
        if i % 20 == 0:
            await asyncio.sleep(0.5)

    mysql_conn.close()
    mongo_client.close()

    print(f"\n[Scraper] Done. ✓ {ok_count} succeeded  ✗ {fail_count} failed  (total {total})")


if __name__ == "__main__":
    asyncio.run(run())
