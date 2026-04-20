"""
ws_manager.py  –  WebSocket connection manager, lobby, matchmaking & game rooms.
"""
import json
import uuid
import asyncio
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
    
    # FIX: Tell the database this user is back online before we broadcast!
    # This solves the "Leaderboard -> Lobby" missing player bug.
    from db.mysql_client import set_online
    set_online(uid, True)
    
    await broadcast_lobby_update()


async def lobby_disconnect(uid: str):
    """
    Called when the lobby WebSocket closes.
    Includes a 2-second debounce to prevent flickering on page refresh.
    """
    _lobby_connections.pop(uid, None)

    # Wait 2 seconds to see if this is just a page refresh
    await asyncio.sleep(2)
    
    # If the user's WebSocket reconnected during the delay, abort the disconnect!
    if uid in _lobby_connections:
        return

    # Only mark offline if the player is NOT in the middle of an active game.
    # If they ARE in a game, the game's room_disconnect() will set them offline.
    in_active_game = any(
        uid in room["players"] and room["active"]
        for room in _game_rooms.values()
    )
    
    if not in_active_game:
        from db.mysql_client import set_online
        set_online(uid, False)
        
    # Broadcast update regardless so the lobby reflects the final state
    await broadcast_lobby_update()


# ── Explicit user cleanup (called from logout) ─────────────────────────────────

async def cleanup_user(uid: str):
    """
    BUG F FIX: logout() needs to clean up WS state in addition to the DB.
    Forfeit any active game, remove from lobby registry, mark offline, broadcast.
    """
    # Forfeit any active game
    for room_id, room in list(_game_rooms.items()):
        if uid in room["players"] and room["active"]:
            await _handle_forfeit(room_id, uid)
            break

    # Remove from lobby
    _lobby_connections.pop(uid, None)


# ── Challenge / matchmaking ────────────────────────────────────────────────────

async def send_challenge(challenger_uid: str, target_uid: str):
    """
    BUG E FIX: challenge_request now includes from_name so the lobby
    modal can display a human name instead of a raw UID.
    """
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
    """
    BUG C + D FIX: game_start now includes opponent_name, my_elo, and
    opponent_elo so the game page can display human names and live ELO
    values instead of raw UIDs and dashes.
    """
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

    # Look up both players' names and ELOs for the game_start payload
    from db.mysql_client import get_user
    challenger_row = get_user(challenger_uid) or {}
    target_row     = get_user(target_uid)     or {}
    challenger_name = challenger_row.get("name", challenger_uid)
    target_name     = target_row.get("name",     target_uid)
    challenger_elo  = challenger_row.get("elo_rating", 1200)
    target_elo      = target_row.get("elo_rating",     1200)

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
            is_challenger = (uid == challenger_uid)
            my_name       = challenger_name  if is_challenger else target_name
            opp_uid       = target_uid       if is_challenger else challenger_uid
            opp_name      = target_name      if is_challenger else challenger_name
            my_elo        = challenger_elo   if is_challenger else target_elo
            opp_elo       = target_elo       if is_challenger else challenger_elo
            await _send(ws, {
                "type":         "game_start",
                "room_id":      room_id,
                "symbol":       room["symbols"][uid],
                "my_name":      my_name,
                "opponent_uid": opp_uid,
                "opponent_name": opp_name,
                "my_elo":       my_elo,
                "opponent_elo": opp_elo,
                "your_turn":    is_challenger,
            })


# ── Game room lifecycle ────────────────────────────────────────────────────────

def room_connect(room_id: str, uid: str, ws: WebSocket):
    if room_id in _game_rooms:
        _game_rooms[room_id]["ws"][uid] = ws


async def room_disconnect(room_id: str, uid: str):
    """
    BUG A FIX (continued): this is now the ONLY place forfeits happen.
    BUG B FIX (continued): marks the player offline and broadcasts
    whenever the game WS closes and they are not in the lobby.
    """
    room = _game_rooms.get(room_id)

    if room and room["active"]:
        await _handle_forfeit(room_id, uid)
    # If room is gone (game ended normally via handle_move), no forfeit needed.

    # Mark offline if the player is no longer in the lobby.
    # (They'll come back online when they reconnect to /ws/lobby.)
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

    for p_uid in players:
        ws = room["ws"].get(p_uid)
        if ws:
            await _send(ws, event)

    if not room["active"]:
        _game_rooms.pop(room_id, None)
