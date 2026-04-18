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
- MySQL 8.x / MariaDB running on localhost (or configure via env vars)
- MongoDB 7.x running on localhost (or configure via env vars)
- CMake + dlib build deps for `face-recognition` (see platform-specific sections below)

---

## Installation - Fedora

> Tested on Fedora 43.

### 1. Install Dependencies

```bash
sudo dnf update
sudo dnf install -cmake gcc gcc-c++ make \
    openblas-devel lapack-devel \
    python3.11 python3.11-devel \
    git curl
```

### 2. Install and Start MariaDB

```bash
sudo dnf install -y mariadb mariadb-server
sudo systemctl enable --now mariadb
sudo mysql_secure_installation   # optional btw
```

### 3. Install and Start MongoDB


```bash
sudo tee /etc/yum.repos.d/mongodb-org-7.0.repo << 'EOF'
[mongodb-org-7.0]
name=MongoDB Repository
baseurl=https://repo.mongodb.org/yum/redhat/9/mongodb-org/7.0/x86_64/
gpgcheck=1
enabled=1
gpgkey=https://pgp.mongodb.com/server-7.0.asc
EOF

sudo dnf install -y mongodb-org
sudo systemctl enable --now mongod
```

### 4. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```
Now restart your shell or open a new terminal window. Also, could run
```bash
source $HOME/.local/bin/env
```
Now you can clone the repo and start.

If `face_recognition_models` fails to import:
```bash
uv add "setuptools<72"
```

---

## Installation - Debian / Ubuntu

> ⚠️ **Not tested on Debian/Ubuntu - will be verified later.** These instructions theoretically work but have not been verified.

### 1. Install Dependencies

```bash
sudo apt update
sudo apt install -y cmake build-essential \
    libopenblas-dev liblapack-dev \
    python3.11 python3.11-dev \
    git curl
```

### 2. Install and Start MySQL

```bash
sudo apt install -y mysql-server
sudo systemctl enable --now mysql
```

### 3. Install and Start MongoDB

```bash
curl -fsSL https://pgp.mongodb.com/server-7.0.asc | \
    sudo gpg -o /usr/share/keyrings/mongodb-server-7.0.gpg --dearmor

echo "deb [ arch=amd64,arm64 signed-by=/usr/share/keyrings/mongodb-server-7.0.gpg ] \
https://repo.mongodb.org/apt/ubuntu jammy/mongodb-org/7.0 multiverse" | \
sudo tee /etc/apt/sources.list.d/mongodb-org-7.0.list

sudo apt update
sudo apt install -y mongodb-org
sudo systemctl enable --now mongod
```

### 4. Install UV Package Manager

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
source $HOME/.local/bin/env
```
Now you can Clone and start

## Environment Variables

All optional - defaults are shown:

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

## Initalize uv
First cd into the app. execute
```python
uv init
uv sync
```

## Run Scraper

The scraper creates the MySQL database and tables automatically on first run.

```bash
uv run python scraper.py
```

The scraper will:
- Create the `arena` database and tables if they don't exist
- Iterate through `batch_data.csv`
- Fetch `https://firstname.lastname/images/pfp.jpg` for each student's pfp
- On success: INSERT into MySQL and UPSERT image into MongoDB
- Gracefully skip 404s as instructed

---

## Start the Web Server

```bash
uv run uvicorn main:app --reload --host 0.0.0.0 --port 6767
```

Then open: **http://localhost:6767** (ik im funny)

For production:
```bash
uv run uvicorn main:app --host 0.0.0.0 --port 6767 --workers 1
```

> **Note on startup:** The facial recognition encoding cache is built on the first login attempt, not at startup. The first person to authenticate will experience a delay of several minutes while encodings are computed for all profile images. Every subsequent login is fast.

---

## Testing with Two Users

To test the lobby and matchmaking with two users on the same machine, use **two different browsers** (e.g. Chrome + Firefox). Do not use two tabs or two incognito windows in the same browser - they share cookies and will conflict, causing users to overwrite each other's sessions.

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
project-isstards/
├── pyproject.toml                  # uv project file
├── Project.pdf                     # Assignment specification
├── README.md
├── batch_data.csv                  # provided student data
├── facial_recognition_module.py    # provided black-box (do not modify)
├── scraper.py                      # Phase 1: data harvester
├── main.py                         # Phase 2–4: FastAPI app
├── session.py                      # Server-side session store
├── ws_manager.py                   # WebSocket manager + game logic
├── uv.lock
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
6. **Face recognition threshold**: The provided `facial_recognition_module.py` uses an internal threshold of `0.7`. This is not modified.
7. **Image format**: Profile images are stored in MongoDB as Base64 strings. The `facial_recognition_module.py` handles both raw bytes and Base64 strings transparently.
8. **Two-user testing**: Testing two simultaneous users requires two different browsers. Same-browser tabs share cookies and will conflict.
