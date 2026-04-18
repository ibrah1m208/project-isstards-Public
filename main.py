"""
main.py  –  FastAPI entry point for the Identity-Verified Multiplayer Arena.

Start with:
    uv run uvicorn main:app --reload --host 0.0.0.0 --port 6767
"""

import json
import os
import sys
from contextlib import asynccontextmanager

from fastapi import (
    Cookie,
    Depends,
    FastAPI,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from db import mysql_client as mysql
from db import mongo_client as mongo
from session import create_session, delete_session, get_session
import ws_manager as wm

sys.path.insert(0, os.path.dirname(__file__))
from facial_recognition_module import find_closest_match, build_encodings_cache
_encodings_cache: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _encodings_cache
    mysql.init_db()
    yield



app = FastAPI(title="CS6.201 Arena", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


# ── Auth dependency ────────────────────────────────────────────────────────────

def require_session(arena_session: str = Cookie(default=None)):
    if not arena_session:
        raise HTTPException(status_code=401, detail="Not authenticated")
    s = get_session(arena_session)
    if not s:
        raise HTTPException(status_code=401, detail="Session expired")
    return s


# ── Pages ──────────────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def root():
    with open("static/login.html") as f:
        return HTMLResponse(f.read())


@app.get("/lobby", response_class=HTMLResponse)
async def lobby_page(session=Depends(require_session)):
    with open("static/lobby.html") as f:
        return HTMLResponse(f.read())


@app.get("/game", response_class=HTMLResponse)
async def game_page(session=Depends(require_session)):
    with open("static/game.html") as f:
        return HTMLResponse(f.read())


@app.get("/leaderboard", response_class=HTMLResponse)
async def leaderboard_page():
    with open("static/leaderboard.html") as f:
        return HTMLResponse(f.read())


# ── Auth endpoints ─────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    image_data: str  # Base64-encoded webcam frame


@app.post("/api/login")
async def login(req: LoginRequest):
    global _encodings_cache
    if not _encodings_cache:
        db_images = await mongo.get_all_images()
        _encodings_cache = build_encodings_cache(db_images)
    
    matched_uid = find_closest_match(req.image_data, _encodings_cache)
    if matched_uid is None:
        raise HTTPException(status_code=401, detail="Face not recognised. Please try again.")

    user = mysql.get_user(matched_uid)
    if not user:
        raise HTTPException(status_code=401, detail="User record not found in database.")

    token = create_session(matched_uid, user["name"])
    mysql.set_online(matched_uid, True)
    await wm.broadcast_lobby_update()

    resp = JSONResponse({"uid": matched_uid, "name": user["name"]})
    resp.set_cookie(
        "arena_session", token,
        httponly=True, samesite="lax", max_age=60 * 60 * 8,
    )
    return resp

@app.post("/api/logout")
async def logout(
    arena_session: str = Cookie(default=None),
    session=Depends(require_session),
):
    """
    BUG F FIX: previous version only called mysql.set_online() and
    broadcast_lobby_update(), leaving game rooms alive and the uid
    present in _lobby_connections indefinitely.
    Now calls wm.cleanup_user() which forfeits any active game and
    removes the user from all in-memory registries before marking
    them offline in MySQL.
    """
    uid = session["uid"]

    # Clean up WebSocket state (forfeit game if active, remove from lobby dict)
    await wm.cleanup_user(uid)

    # Mark offline in DB and invalidate session
    mysql.set_online(uid, False)
    delete_session(arena_session)
    await wm.broadcast_lobby_update()

    resp = JSONResponse({"ok": True})
    resp.delete_cookie("arena_session")
    return resp


@app.get("/api/me")
async def me(session=Depends(require_session)):
    """Return session info with current ELO from MySQL."""
    user = mysql.get_user(session["uid"])
    return {
        "uid":        session["uid"],
        "name":       session["name"],
        "elo_rating": user["elo_rating"] if user else 1200,
    }


@app.get("/api/leaderboard")
async def leaderboard():
    return mysql.get_leaderboard()


# ── Lobby WebSocket ────────────────────────────────────────────────────────────

@app.websocket("/ws/lobby")
async def ws_lobby(
    websocket: WebSocket,
    arena_session: str = Cookie(default=None),
):
    if not arena_session:
        await websocket.close(code=4001)
        return
    s = get_session(arena_session)
    if not s:
        await websocket.close(code=4001)
        return

    uid = s["uid"]
    await websocket.accept()
    await wm.lobby_connect(uid, websocket)

    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            mtype = msg.get("type")

            if mtype == "challenge":
                target_uid = msg.get("target_uid")
                if target_uid:
                    await wm.send_challenge(uid, target_uid)

            elif mtype == "challenge_response":
                challenger_uid = msg.get("challenger_uid")
                accepted = msg.get("accepted", False)
                if challenger_uid:
                    await wm.respond_challenge(uid, challenger_uid, accepted)

    except WebSocketDisconnect:
        await wm.lobby_disconnect(uid)


# ── Game WebSocket ─────────────────────────────────────────────────────────────

@app.websocket("/ws/game/{room_id}")
async def ws_game(
    websocket: WebSocket,
    room_id: str,
    arena_session: str = Cookie(default=None),
):
    if not arena_session:
        await websocket.close(code=4001)
        return
    s = get_session(arena_session)
    if not s:
        await websocket.close(code=4001)
        return

    uid = s["uid"]
    await websocket.accept()
    wm.room_connect(room_id, uid, websocket)

    try:
        while True:
            msg = json.loads(await websocket.receive_text())
            if msg.get("type") == "move":
                cell = msg.get("cell")
                if isinstance(cell, int) and 0 <= cell <= 8:
                    await wm.handle_move(room_id, uid, cell)
    except WebSocketDisconnect:
        await wm.room_disconnect(room_id, uid)
