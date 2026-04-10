# INSTRUCTIONS TO RUN SERVER

## Debian / Ubuntu

### Prerequisites
- Python 3.11 (mandatory — face-recognition requires it)
- MariaDB / MySQL running on localhost:3306
- MongoDB running on localhost:27017
- uv package manager: https://github.com/astral-sh/uv

### 1 — Install system build deps for dlib / face-recognition
```bash
sudo apt update
sudo apt install -y cmake build-essential \
    libopenblas-dev liblapack-dev \
    libx11-dev libgtk-3-dev
```

### 2 — Install Python 3.11 (if not present)
```bash
sudo apt install -y python3.11 python3.11-dev
```

### 3 — Install uv
```bash
curl -Lsf https://astral.sh/uv/install.sh | sh
source $HOME/.cargo/env   # or restart shell
```

### 4 — Clone repo and install Python deps
```bash
git clone <your-repo-url> arena && cd arena
uv sync
# If face_recognition_models fails to import, run:
uv add "setuptools<72"
```

### 5 — Start databases
```bash
sudo systemctl start mariadb   # or: sudo systemctl start mysql
sudo systemctl start mongod
```

### 6 — Populate databases (run scraper once)
```bash
uv run python scraper.py
```

### 7 — Start the server
```bash
uv run uvicorn main:app --reload --host 0.0.0.0 --port 6767
```
Open: http://localhost:6767

---

## Red Hat / Fedora

### Prerequisites
- Python 3.11 (Mandatory for Face Recog software)
- MariaDB running on localhost:3306
- MongoDB running on localhost:27017
- uv package manager (https://github.com/astral-sh/uv) THIS IS VERY IMPORTANT

### Installation
1. Clone the repo and cd into it
2. Run: `uv sync`
3. If face_recognition_models fails to import, follow instructions in error message. If still fails, run:
   `uv add "setuptools<72"`

### Database Setup
Start MariaDB:
```bash
sudo systemctl start mariadb
```

Start MongoDB:
```bash
sudo systemctl start mongod
```

Run to fetch student profile images:
```bash
uv run python scraper.py
```

This reads batch_data.csv, fetches profile images, and populates:
- MySQL: user metadata (uid, name, elo_rating, is_online)
- MongoDB: profile images as base64 strings

### Start the Server
```bash
uv run uvicorn main:app --reload --host 0.0.0.0 --port 6767
```

Then open: http://localhost:6767

1. Allow camera access on the login page
2. Position your face and click Authenticate
3. Face recognition runs against all scraped profiles
4. On match, you are redirected to the lobby
