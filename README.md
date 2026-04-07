# CS6.201 — Identity-Verified Multiplayer Arena

Full-stack real-time multiplayer web app with biometric facial authentication, WebSocket game lobby, Tic-Tac-Toe, and Elo ratings.

---

## Database Schemas

### MySQL (relational metadata)

```sql
CREATE TABLE users (
    uid         VARCHAR(20)  PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    elo_rating  INT          NOT NULL DEFAULT 1200,
    is_online   BOOLEAN      NOT NULL DEFAULT FALSE
);

CREATE TABLE matches (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    uid_a       VARCHAR(20) NOT NULL,
    uid_b       VARCHAR(20) NOT NULL,
    winner_uid  VARCHAR(20),
    outcome     ENUM('win','draw','forfeit') NOT NULL,
    played_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (uid_a) REFERENCES users(uid),
    FOREIGN KEY (uid_b) REFERENCES users(uid)
);
```

### MongoDB (binary asset storage)

Collection: `arena_images.profile_images`

```json
{
  "uid": "2025101002",
  "image": "<base64-encoded JPEG string>"
}
```

Images are stored as Base64 strings (the provided `facial_recognition_module.py` accepts both raw bytes and Base64 strings transparently).

---

## Prerequisites

- Python ≥ 3.11
- [uv](https://github.com/astral-sh/uv) package manager
- MySQL 8.x running on localhost (or configure via env vars)
- MongoDB 6.x running on localhost (or configure via env vars)
- CMake + dlib build deps for `face-recognition`:
  ```bash
  # Ubuntu/Debian
  sudo apt install cmake build-essential libopenblas-dev liblapack-dev
  # macOS
  brew install cmake
  ```

---

## Installation

```bash
# 1. Clone / navigate to the repo
cd arena

# 2. Install all dependencies
uv sync

# 3. (Optional) install face-recognition deps explicitly
uv add face-recognition numpy Pillow
```

---

## Environment Variables

All optional — defaults are shown:

| Variable | Default | Description |
|---|---|---|
| `MYSQL_HOST` | `localhost` | MySQL host |
| `MYSQL_PORT` | `3306` | MySQL port |
| `MYSQL_USER` | `root` | MySQL user |
| `MYSQL_PASSWORD` | `password` | MySQL password |
| `MYSQL_DB` | `arena` | MySQL database name |
| `MONGO_URI` | `mongodb://localhost:27017` | MongoDB connection URI |
| `MONGO_DB` | `arena_images` | MongoDB database name |
| `BATCH_CSV` | `batch_data.csv` | Path to the batch CSV file |

---

## Initialise Databases & Run Scraper (Phase 1)

The scraper creates the MySQL database and tables automatically on first run.

```bash
uv run python scraper.py
```

The scraper will:
- Create the `arena` MySQL database and both tables if they don't exist
- Iterate through `batch_data.csv`
- Fetch `https://<website_url>/images/pfp.jpg` for each student
- On success: INSERT into MySQL + UPSERT image into MongoDB
- Gracefully skip 404s, timeouts, and connection errors

---

## Start the Web Server

```bash
uv run uvicorn main:app --reload --host 0.0.0.0 --port 8000
```

Then open: **http://localhost:8000**

For production (no reload):
```bash
uv run uvicorn main:app --host 0.0.0.0 --port 8000 --workers 1
```

> Note: Use `--workers 1` because the WebSocket connection manager and session store are in-memory. Multi-worker setups require a shared store (Redis).

---

## Application Routes

| Route | Description |
|---|---|
| `GET /` | Login page (webcam biometric capture) |
| `GET /lobby` | Live player lobby (requires session) |
| `GET /game` | Tic-Tac-Toe game (requires session) |
| `GET /leaderboard` | Global Elo leaderboard (public) |
| `POST /api/login` | Biometric login endpoint |
| `POST /api/logout` | Logout endpoint |
| `GET /api/me` | Current session info |
| `GET /api/leaderboard` | Leaderboard JSON |
| `WS /ws/lobby` | Lobby WebSocket (presence + matchmaking) |
| `WS /ws/game/{room_id}` | Game room WebSocket |

---

## Project Structure

```
arena/
├── pyproject.toml                  # uv project file
├── README.md
├── batch_data.csv                  # provided student data
├── facial_recognition_module.py    # provided black-box (do not modify)
├── scraper.py                      # Phase 1: data harvester
├── main.py                         # Phase 2–4: FastAPI app
├── session.py                      # Server-side session store
├── ws_manager.py                   # WebSocket manager + game logic
├── db/
│   ├── __init__.py
│   ├── mysql_client.py             # MySQL helpers (sync)
│   └── mongo_client.py             # MongoDB helpers (async/Motor)
└── static/
    ├── login.html                  # Biometric login page
    ├── lobby.html                  # Live player lobby
    ├── game.html                   # Tic-Tac-Toe game
    └── leaderboard.html            # Global rankings
```

---

## Assumptions

1. **URL scheme**: The `website_url` values in `batch_data.csv` do not include a scheme. The scraper prepends `https://`.
2. **Session storage**: Sessions are stored in-memory (Python dict). On server restart, all sessions are cleared and users must re-authenticate. For production, swap for Redis or a signed cookie.
3. **WebSocket auth**: Cookies are forwarded automatically by browsers for same-origin WebSocket connections. The WebSocket endpoints read the `arena_session` cookie directly.
4. **Elo on disconnect**: If a player disconnects mid-game, the remaining player receives a forfeit win and Elo is updated immediately.
5. **Single-worker**: The WebSocket manager uses in-memory state. The server must run with `--workers 1`.
6. **Face recognition threshold**: The provided `facial_recognition_module.py` uses an internal threshold of `0.5`. This is not modified.
7. **Image format**: Profile images are stored in MongoDB as Base64 strings. The `facial_recognition_module.py` handles both raw bytes and Base64 strings transparently.
