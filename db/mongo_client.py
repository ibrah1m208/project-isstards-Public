"""
db/mongo_client.py
Async MongoDB helper via Motor for FastAPI.
Images stored as Base64 strings keyed by uid.
"""
import base64
import os

from motor.motor_asyncio import AsyncIOMotorClient

_client: AsyncIOMotorClient | None = None


def get_client() -> AsyncIOMotorClient:
    global _client
    if _client is None:
        uri = os.getenv("MONGO_URI", "mongodb://localhost:27017")
        _client = AsyncIOMotorClient(uri)
    return _client


def get_collection():
    db_name = os.getenv("MONGO_DB", "arena_images")
    return get_client()[db_name]["profile_images"]


# ── Image helpers ──────────────────────────────────────────────────────────────

async def upsert_image(uid: str, image_bytes: bytes):
    col = get_collection()
    b64 = base64.b64encode(image_bytes).decode()
    await col.update_one(
        {"uid": uid},
        {"$set": {"uid": uid, "image": b64}},
        upsert=True,
    )


async def get_all_images() -> dict[str, str]:
    """Returns {uid: base64_string}"""
    col = get_collection()
    result = {}
    async for doc in col.find({}, {"uid": 1, "image": 1, "_id": 0}):
        result[doc["uid"]] = doc["image"]
    return result


async def get_image(uid: str) -> str | None:
    col = get_collection()
    doc = await col.find_one({"uid": uid}, {"image": 1, "_id": 0})
    return doc["image"] if doc else None
