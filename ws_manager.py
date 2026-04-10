"""
ws_manager.py  –  WebSocket connection manager, lobby, matchmaking & game rooms.
"""
import json
import uuid
from typing import Optional

from fastapi import WebSocket


# ── Connection registry ────────────────────────────────────────────────────────

# uid → WebSocket  (lobby connections)
_lobby_connections: dict[str, WebSocket] = {}

# room_id → {"players": [uid_a, uid_b], "ws": {uid: WebSocket},
#             "board": list, "turn": uid, "active": bool, "symbols": {uid: str}}
_game_rooms: dict[str, dict] = {}

# pending challenges: challenger_uid → target_uid
_pending_challenges: dict[str, str] = {}


# ── Broadcast helpers ──────────────────────────────────────────────────────────

async def _send(ws: WebSocket, msg: dict):
    try:
        await ws.send_text(json.dumps(msg))
    except Exception:
        pass


async def broadcast_lobby_update():
    """Send the current online-user list to every lobby connection."""
    from db.mysql_client import get_online_users
    users = get_online_users()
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
    await broadcast_lobby_update()


async def lobby_disconnect(uid: str):
    """
    BUG FIX: original code called set_online() while the uid was still in
    _lobby_connections.  broadcast_lobby_update() queries MySQL (so the
    is_online=FALSE is reflected correctly), but the dead socket remained in
    the in-memory dict during that broadcast window.  Reordered to:
      1. remove from in-memory dict first
      2. mark offline in MySQL
      3. handle any active game forfeit
      4. broadcast the clean state
    """
    from db.mysql_client import set_online

    # 1. Remove from in-memory lobby registry immediately
    _lobby_connections.pop(uid, None)

    # 2. Mark offline in MySQL
    set_online(uid, False)

    # 3. Forfeit any active game this player was in
    for room_id, room in list(_game_rooms.items()):
        if uid in room["players"] and room["active"]:
            await _handle_forfeit(room_id, uid)
            break

    # 4. Broadcast updated presence to all remaining lobby connections
    await broadcast_lobby_update()


# ── Challenge / matchmaking ────────────────────────────────────────────────────

async def send_challenge(challenger_uid: str, target_uid: str):
    _pending_challenges[challenger_uid] = target_uid
    target_ws = _lobby_connections.get(target_uid)
    if target_ws:
        await _send(target_ws, {
            "type": "challenge_request",
            "from_uid": challenger_uid,
        })


async def respond_challenge(target_uid: str, challenger_uid: str, accepted: bool):
    challenger_ws = _lobby_connections.get(challenger_uid)

    if not accepted:
        _pending_challenges.pop(challenger_uid, None)
        if challenger_ws:
            await _send(challenger_ws, {
                "type": "challenge_declined",
                "by_uid": target_uid,
            })
        return

    _pending_challenges.pop(challenger_uid, None)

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

    target_ws = _lobby_connections.get(target_uid)
    for uid, ws in [(challenger_uid, challenger_ws), (target_uid, target_ws)]:
        if ws:
            await _send(ws, {
                "type": "game_start",
                "room_id": room_id,
                "symbol": room["symbols"][uid],
                "opponent_uid": target_uid if uid == challenger_uid else challenger_uid,
                "your_turn": uid == challenger_uid,
            })


# ── Game room lifecycle ────────────────────────────────────────────────────────

def room_connect(room_id: str, uid: str, ws: WebSocket):
    if room_id in _game_rooms:
        _game_rooms[room_id]["ws"][uid] = ws


async def room_disconnect(room_id: str, uid: str):
    if room_id not in _game_rooms:
        return
    room = _game_rooms[room_id]
    if room["active"]:
        await _handle_forfeit(room_id, uid)


async def _handle_forfeit(room_id: str, disconnected_uid: str):
    """
    BUG FIX: original called update_elo() without is_forfeit=True, so
    disconnection losses were recorded as normal 'win' outcomes in the
    matches table instead of 'forfeit'.
    """
    from db.mysql_client import update_elo

    room = _game_rooms.get(room_id)
    if not room or not room["active"]:
        return

    room["active"] = False
    players = room["players"]
    winner_uid = next((p for p in players if p != disconnected_uid), None)

    if winner_uid:
        outcome = "a_wins" if players[0] == winner_uid else "b_wins"
        # Pass is_forfeit=True so the match is recorded correctly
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


# ── Move handling ──────────────────────────────────────────────────────────────

def _check_winner(board: list) -> Optional[str]:
    lines = [
        (0, 1, 2), (3, 4, 5), (6, 7, 8),
        (0, 3, 6), (1, 4, 7), (2, 5, 8),
        (0, 4, 8), (2, 4, 6),
    ]
    for a, b, c in lines:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return None


async def handle_move(room_id: str, uid: str, cell: int):
    room = _game_rooms.get(room_id)
    if not room or not room["active"]:
        return

    # Anti-cheat: validate turn
    if room["turn"] != uid:
        ws = room["ws"].get(uid)
        if ws:
            await _send(ws, {"type": "error", "message": "Not your turn"})
        return

    # Anti-cheat: validate cell is empty
    if room["board"][cell] is not None:
        ws = room["ws"].get(uid)
        if ws:
            await _send(ws, {"type": "error", "message": "Cell already taken"})
        return

    # Apply move server-side
    symbol = room["symbols"][uid]
    room["board"][cell] = symbol

    players = room["players"]
    other_uid = players[1] if players[0] == uid else players[0]
    room["turn"] = other_uid

    winner_symbol = _check_winner(room["board"])
    is_draw = all(c is not None for c in room["board"])

    if winner_symbol:
        room["active"] = False
        winner_uid = uid
        outcome = "a_wins" if players[0] == winner_uid else "b_wins"
        from db.mysql_client import update_elo
        update_elo(players[0], players[1], outcome)
        event = {
            "type": "game_over",
            "board": room["board"],
            "result": "win",
            "winner_uid": winner_uid,
        }
    elif is_draw:
        room["active"] = False
        from db.mysql_client import update_elo
        update_elo(players[0], players[1], "draw")
        event = {
            "type": "game_over",
            "board": room["board"],
            "result": "draw",
            "winner_uid": None,
        }
    else:
        event = {
            "type": "board_update",
            "board": room["board"],
            "turn": room["turn"],
        }

    # Broadcast to both players in the room
    for p_uid in players:
        ws = room["ws"].get(p_uid)
        if ws:
            await _send(ws, event)

    if not room["active"]:
        _game_rooms.pop(room_id, None)
