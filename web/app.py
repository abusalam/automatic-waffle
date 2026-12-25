import hmac
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from faster_whisper import WhisperModel
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.staticfiles import StaticFiles


logger = logging.getLogger("voice-desk")
RECORDINGS_DIR = Path(os.getenv("RECORDINGS_DIR", "/recordings"))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "/data/calls.sqlite3"))
MODEL_DIR = os.getenv("MODEL_DIR", "/models/whisper")
MODEL_NAME = os.getenv("WHISPER_MODEL", "tiny")
USERNAME = os.getenv("DASHBOARD_USERNAME", "admin")
PASSWORD = os.environ["DASHBOARD_PASSWORD"]
SESSION_TTL_SECONDS = 8 * 60 * 60
RECORDING_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
SESSIONS: dict[str, float] = {}
LOGIN_ATTEMPTS: dict[str, list[float]] = {}
STATE_LOCK = threading.Lock()
bearer_scheme = HTTPBearer(auto_error=False)


def connect_database() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database() -> None:
    with connect_database() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS recordings (
                filename TEXT PRIMARY KEY,
                recorded_at REAL NOT NULL,
                duration_seconds REAL NOT NULL DEFAULT 0,
                transcript TEXT NOT NULL DEFAULT '',
                language TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'queued',
                error TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS recordings_recorded_at ON recordings(recorded_at)"
        )
        connection.execute(
            "UPDATE recordings SET state = 'queued' WHERE state = 'processing'"
        )


class LoginRequest(BaseModel):
    username: str
    password: str


def check_login_rate_limit(client_ip: str) -> None:
    now = time.time()
    with STATE_LOCK:
        attempts = [attempt for attempt in LOGIN_ATTEMPTS.get(client_ip, []) if now - attempt < 60]
        LOGIN_ATTEMPTS[client_ip] = attempts
        if len(attempts) >= 5:
            raise HTTPException(status_code=429, detail="Too many login attempts. Try again shortly.")
        attempts.append(now)


def create_session(client_ip: str, credentials: LoginRequest) -> str:
    check_login_rate_limit(client_ip)
    valid_user = hmac.compare_digest(credentials.username, USERNAME)
    valid_password = hmac.compare_digest(credentials.password, PASSWORD)
    if not (valid_user and valid_password):
        raise HTTPException(status_code=401, detail="Incorrect username or password")

    token = secrets.token_urlsafe(32)
    with STATE_LOCK:
        SESSIONS[token] = time.time() + SESSION_TTL_SECONDS
    return token


def require_session(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> str:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Sign in to view call recordings")
    with STATE_LOCK:
        expires_at = SESSIONS.get(credentials.credentials)
        if expires_at is None or expires_at <= time.time():
            SESSIONS.pop(credentials.credentials, None)
            raise HTTPException(status_code=401, detail="Session expired. Sign in again.")
    return credentials.credentials


def recording_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as recording:
            return recording.getnframes() / recording.getframerate()
    except (wave.Error, EOFError, ZeroDivisionError):
        return 0


def transcribe_recordings() -> None:
    model: WhisperModel | None = None
    while True:
        try:
            if model is None:
                logger.info("Loading CPU transcription model %s", MODEL_NAME)
                model = WhisperModel(
                    MODEL_NAME,
                    device="cpu",
                    compute_type="int8",
                    download_root=MODEL_DIR,
                    cpu_threads=max(1, int(os.getenv("CPU_THREADS", str(os.cpu_count() or 1)))),
                )
                logger.info("Transcription model is ready")

            now = time.time()
            for path in RECORDINGS_DIR.glob("*.wav"):
                completion_marker = path.with_suffix(".done")
                if not path.is_file() or not completion_marker.is_file():
                    continue

                with connect_database() as connection:
                    row = connection.execute(
                        "SELECT state FROM recordings WHERE filename = ?", (path.name,)
                    ).fetchone()
                    if row and row["state"] in ("processing", "ready"):
                        continue
                    connection.execute(
                        """
                        INSERT INTO recordings(filename, recorded_at, duration_seconds, state, updated_at)
                        VALUES (?, ?, ?, 'processing', ?)
                        ON CONFLICT(filename) DO UPDATE SET
                            duration_seconds = excluded.duration_seconds,
                            state = 'processing',
                            error = '',
                            updated_at = excluded.updated_at
                        """,
                        (path.name, path.stat().st_mtime, recording_duration(path), now),
                    )

                try:
                    segments, metadata = model.transcribe(
                        str(path),
                        beam_size=1,
                        condition_on_previous_text=False,
                        vad_filter=True,
                    )
                    transcript = " ".join(segment.text.strip() for segment in segments).strip()
                    with connect_database() as connection:
                        connection.execute(
                            """
                            UPDATE recordings
                            SET transcript = ?, language = ?, state = 'ready', error = '', updated_at = ?
                            WHERE filename = ?
                            """,
                            (transcript, metadata.language or "", time.time(), path.name),
                        )
                    logger.info("Transcribed %s (%s)", path.name, metadata.language)
                except (OSError, RuntimeError, ValueError) as error:
                    logger.exception("Could not transcribe recording %s", path.name)
                    with connect_database() as connection:
                        connection.execute(
                            "UPDATE recordings SET state = 'failed', error = ?, updated_at = ? WHERE filename = ?",
                            (str(error)[:500], time.time(), path.name),
                        )
        except (OSError, RuntimeError, sqlite3.Error, ValueError):
            logger.exception("Recording transcription worker failed; retrying")
            model = None
        time.sleep(5)


@asynccontextmanager
async def lifespan(_: FastAPI):
    initialize_database()
    worker = threading.Thread(target=transcribe_recordings, name="transcriber", daemon=True)
    worker.start()
    yield


app = FastAPI(title="Asterisk Voice Desk", docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/assets", StaticFiles(directory="/app/dist/assets"), name="assets")


@app.middleware("http")
async def prevent_private_response_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse("/app/dist/index.html")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/login")
def login(credentials: LoginRequest, request: Request) -> dict[str, int | str]:
    token = create_session(request.client.host if request.client else "unknown", credentials)
    return {"token": token, "expires_in": SESSION_TTL_SECONDS}


@app.post("/api/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(token: Annotated[str, Depends(require_session)]) -> None:
    with STATE_LOCK:
        SESSIONS.pop(token, None)


@app.get("/api/recordings")
def list_recordings(_: Annotated[str, Depends(require_session)]) -> dict[str, list[dict[str, object]]]:
    recordings: list[dict[str, object]] = []
    existing_names = {
        path.name
        for path in RECORDINGS_DIR.glob("*.wav")
        if path.is_file() and path.with_suffix(".done").is_file()
    }
    with connect_database() as connection:
        rows = connection.execute(
            "SELECT filename, recorded_at, duration_seconds, transcript, language, state, error "
            "FROM recordings ORDER BY recorded_at DESC"
        ).fetchall()
        by_filename = {row["filename"]: row for row in rows}

    for filename in existing_names:
        if not RECORDING_ID_PATTERN.fullmatch(filename.removesuffix(".wav")):
            continue
        path = RECORDINGS_DIR / filename
        row = by_filename.get(filename)
        recordings.append(
            {
                "id": filename.removesuffix(".wav"),
                "recorded_at": row["recorded_at"] if row else path.stat().st_mtime,
                "duration_seconds": row["duration_seconds"] if row else recording_duration(path),
                "transcript": row["transcript"] if row else "",
                "language": row["language"] if row else "",
                "transcript_state": row["state"] if row else "recording",
                "error": row["error"] if row else "",
            }
        )
    recordings.sort(key=lambda item: float(item["recorded_at"]), reverse=True)
    return {"recordings": recordings}


@app.get("/api/recordings/{recording_id}/audio")
def get_recording_audio(
    recording_id: str,
    _: Annotated[str, Depends(require_session)],
) -> FileResponse:
    if not RECORDING_ID_PATTERN.fullmatch(recording_id):
        raise HTTPException(status_code=404, detail="Recording not found")
    path = RECORDINGS_DIR / f"{recording_id}.wav"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Recording not found")
    return FileResponse(path, media_type="audio/wav", filename=path.name)
