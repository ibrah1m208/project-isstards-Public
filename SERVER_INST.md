# INSTRUCTIONS TO RUN SERVER
## Debian
Coming soon...

## Red Hat (fedora)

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
    `sudo systemctl start mariadb`

Start MongoDB:
    `sudo systemctl start mongod`
Run to fetch student profile images (Very bad authentication method, but need cg):
    uv run python scraper.py

This reads batch_data.csv, fetches profile images, and populates:
- MySQL: user metadata (uid, name, elo_rating, is_online)
- MongoDB: profile images as base64 strings

### Start the Server
    uv run uvicorn main:app --reload --host 0.0.0.0 --port 6767

Then open: [0.0.0.0:6767](http://localhost:6767) (ik im funny, deal with it)

1. Allow camera access on the login page
2. Position your face and click Authenticate
3. Face recognition runs against all 270 scraped profiles (again, very bad authentication system)
4. On match, you are redirected phase 3 code
