"""
ws_manager.py  –  WebSocket connection manager, lobby, matchmaking & game rooms.
"""
import json
import uuid
import asyncio
from typing import Optional

from fastapi import WebSocket


# ── Connection registry ────────────────────────────────────────────────────────

_lobby_connections: dict[str, WebSocket] = {}
_game_rooms: dict[str, dict] = {}
_pending_challenges: dict[str, str] = {}


# ── Helpers ────────────────────────────────────────────────────────────────────

def _is_playing(uid: str) -> bool:
    """Check if a user is currently inside an active game room."""
    return any(
        uid in room["players"] and room["active"]
        for room in _game_rooms.values()
    )

async def _send(ws: WebSocket, msg: dict):
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        pass


async def broadcast_lobby_update():
    """Send the current online-user list, annotated with in-game status."""
    from db.mysql_client import get_online_users
    users = get_online_users()
    
    # Inject the in-game status for the frontend UI
    for u in users:
        u["is_playing"] = _is_playing(u["uid"])

    msg = {"type": "lobby_update", "users": users}
    dead = []
    for uid, ws in list(_lobby_connections.items()):
        try:
            await _send(ws, msg)
        except Exception:
            dead.append(uid)
    for uid in dead:
        _lobby_connections.pop(uid, None)


# ── Lobby lifecycle ────────────────────────────────────────────────────────────

async def lobby_connect(uid: str, ws: WebSocket):
    _lobby_connections[uid] = ws
    from db.mysql_client import set_online
    set_online(uid, True)
    await broadcast_lobby_update()


async def lobby_disconnect(uid: str):
    _lobby_connections.pop(uid, None)
    await asyncio.sleep(2)
    
    if uid in _lobby_connections:
        return

    if not _is_playing(uid):
        from db.mysql_client import set_online
        set_online(uid, False)
        
    await broadcast_lobby_update()


async def cleanup_user(uid: str):
    for room_id, room in list(_game_rooms.items()):
        if uid in room["players"] and room["active"]:
            await _handle_forfeit(room_id, uid)
            break
    _lobby_connections.pop(uid, None)


# ── Challenge / matchmaking ────────────────────────────────────────────────────

async def send_challenge(challenger_uid: str, target_uid: str):
    # EXPLOIT FIX: Prevent challenging if either player is already in a game
    if _is_playing(challenger_uid) or _is_playing(target_uid):
        ws = _lobby_connections.get(challenger_uid)
        if ws:
            await _send(ws, {"type": "error", "message": "Player is currently in a game."})
        return

    _pending_challenges[challenger_uid] = target_uid
    target_ws = _lobby_connections.get(target_uid)
    
    if target_ws:
        from db.mysql_client import get_user
        challenger = get_user(challenger_uid)
        from_name = challenger["name"] if challenger else challenger_uid
        await _send(target_ws, {
            "type": "challenge_request",
            "from_uid": challenger_uid,
            "from_name": from_name,
        })


async def respond_challenge(target_uid: str, challenger_uid: str, accepted: bool):
    challenger_ws = _lobby_connections.get(challenger_uid)
    target_ws = _lobby_connections.get(target_uid)

    # EXPLOIT FIX: Ensure this is the most recent challenge they sent.
    # If Saseeth challenged A, then B. A accepting should fail.
    expected_target = _pending_challenges.get(challenger_uid)
    if expected_target != target_uid:
        if target_ws:
            await _send(target_ws, {"type": "error", "message": "Challenge expired or invalid."})
        return

    _pending_challenges.pop(challenger_uid, None)

    if not accepted:
        if challenger_ws:
            await _send(challenger_ws, {"type": "challenge_declined", "by_uid": target_uid})
        return

    # EXPLOIT FIX: Final check before creating the room
    if _is_playing(challenger_uid) or _is_playing(target_uid):
        if target_ws:
            await _send(target_ws, {"type": "error", "message": "A player is already in a match."})
        if challenger_ws:
            await _send(challenger_ws, {"type": "error", "message": "A player is already in a match."})
        return

    from db.mysql_client import get_user
    challenger_row = get_user(challenger_uid) or {}
    target_row     = get_user(target_uid)     or {}
    
    room_id = str(uuid.uuid4())
    room = {
        "players": [challenger_uid, target_uid],
        "ws": {},
        "board": [None] * 9,
        "turn": challenger_uid,
        "active": True,
        "symbols": {challenger_uid: "X", target_uid: "O"},
    }
    _game_rooms[room_id] = room

    for uid, ws in [(challenger_uid, challenger_ws), (target_uid, target_ws)]:
        if ws:
            is_challenger = (uid == challenger_uid)
            my_name       = challenger_row.get("name", challenger_uid) if is_challenger else target_row.get("name", target_uid)
            opp_uid       = target_uid if is_challenger else challenger_uid
            opp_name      = target_row.get("name", target_uid) if is_challenger else challenger_row.get("name", challenger_uid)
            
            await _send(ws, {
                "type":         "game_start",
                "room_id":      room_id,
                "symbol":       room["symbols"][uid],
                "my_name":      my_name,
                "opponent_uid": opp_uid,
                "opponent_name": opp_name,
                "my_elo":       challenger_row.get("elo_rating", 1200) if is_challenger else target_row.get("elo_rating", 1200),
                "opponent_elo": target_row.get("elo_rating", 1200) if is_challenger else challenger_row.get("elo_rating", 1200),
                "your_turn":    is_challenger,
            })
            
    # Tell the lobby that these two are now in a game!
    await broadcast_lobby_update()


# ── Game room lifecycle ────────────────────────────────────────────────────────

def room_connect(room_id: str, uid: str, ws: WebSocket):
    if room_id in _game_rooms:
        _game_rooms[room_id]["ws"][uid] = ws


async def room_disconnect(room_id: str, uid: str):
    room = _game_rooms.get(room_id)
    if room and room["active"]:
        await _handle_forfeit(room_id, uid)

    if uid not in _lobby_connections:
        from db.mysql_client import set_online
        set_online(uid, False)
        
    await broadcast_lobby_update()


async def _handle_forfeit(room_id: str, disconnected_uid: str):
    from db.mysql_client import update_elo
    room = _game_rooms.get(room_id)
    if not room or not room["active"]:
        return

    room["active"] = False
    players = room["players"]
    winner_uid = next((p for p in players if p != disconnected_uid), None)

    if winner_uid:
        outcome = "a_wins" if players[0] == winner_uid else "b_wins"
        update_elo(players[0], players[1], outcome, is_forfeit=True)

        winner_ws = room["ws"].get(winner_uid)
        if winner_ws:
            await _send(winner_ws, {
                "type": "game_over",
                "result": "win",
                "reason": "opponent_disconnected",
                "winner_uid": winner_uid,
            })

    _game_rooms.pop(room_id, None)
    await broadcast_lobby_update()


# ── Move handling ──────────────────────────────────────────────────────────────

def _check_winner(board: list) -> Optional[str]:
    lines = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
    for a, b, c in lines:
        if board[a] and board[a] == board[b] == board[c]: return board[a]
    return None


async def handle_move(room_id: str, uid: str, cell: int):
    room = _game_rooms.get(room_id)
    if not room or not room["active"]: return

    if room["turn"] != uid or room["board"][cell] is not None:
        ws = room["ws"].get(uid)
        if ws: await _send(ws, {"type": "error", "message": "Invalid move."})
        return

    room["board"][cell] = room["symbols"][uid]
    players = room["players"]
    room["turn"] = players[1] if players[0] == uid else players[0]

    winner_symbol = _check_winner(room["board"])
    is_draw = all(c is not None for c in room["board"])

    if winner_symbol or is_draw:
        room["active"] = False
        from db.mysql_client import update_elo
        outcome = "draw" if is_draw else ("a_wins" if players[0] == uid else "b_wins")
        update_elo(players[0], players[1], outcome)
        
        event = {
            "type": "game_over",
            "board": room["board"],
            "result": "draw" if is_draw else "win",
            "winner_uid": None if is_draw else uid,
        }
    else:
        event = {
            "type": "board_update",
            "board": room["board"],
            "turn": room["turn"],
        }

    for p_uid in players:
        ws = room["ws"].get(p_uid)
        if ws: await _send(ws, event)

    if not room["active"]:
        _game_rooms.pop(room_id, None)
        await broadcast_lobby_update()
