import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import wave
from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated
from uuid import UUID
from urllib.error import HTTPError, URLError
from urllib.request import Request as URLRequest, urlopen

from cryptography.fernet import Fernet
from faster_whisper import WhisperModel
from faster_whisper.utils import download_model
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from huggingface_hub import hf_hub_download
from pydantic import BaseModel, Field
from starlette.staticfiles import StaticFiles


logger = logging.getLogger("voice-desk")
RECORDINGS_DIR = Path(os.getenv("RECORDINGS_DIR", "/recordings"))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "/data/calls.sqlite3"))
MODEL_DIR = os.getenv("MODEL_DIR", "/models/whisper")
MODEL_ROOT = Path(os.getenv("MODEL_ROOT", "/models"))
MODEL_NAME = os.getenv("WHISPER_MODEL", "tiny")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://ollama:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:0.6b")
USERNAME = os.getenv("DASHBOARD_USERNAME", "admin")
PASSWORD = os.environ["DASHBOARD_PASSWORD"]
MODEL_CONFIG_KEY = os.getenv("MODEL_CONFIG_KEY", "")
SESSION_TTL_SECONDS = 8 * 60 * 60
CALL_CONTEXT_TTL_SECONDS = 5 * 60
PREVIOUS_DEFAULT_AI_CALL_CONTEXT = (
    "Do not guess or invent facts. If information is missing, ask a short clarifying question."
)
DEFAULT_AI_CALL_CONTEXT = (
    "At the start of the call, politely ask the person for their name. "
    "Then tell a short, friendly story in 200 words or fewer."
)
RECORDING_ID_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
AI_CALL_ID_PATTERN = re.compile(
    r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"
)
MODEL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
WHISPER_MODELS = ("tiny", "base", "small", "medium", "large-v3", "large-v3-turbo")
VOICE_CATALOG = {
    "en_US-lessac-low": ("en", "en/en_US/lessac/low"),
    "en_US-amy-low": ("en", "en/en_US/amy/low"),
    "en_US-ryan-low": ("en", "en/en_US/ryan/low"),
    "hi_IN-pratham-medium": ("hi", "hi/hi_IN/pratham/medium"),
    "hi_IN-priyamvada-medium": ("hi", "hi/hi_IN/priyamvada/medium"),
    "hi_IN-rohan-medium": ("hi", "hi/hi_IN/rohan/medium"),
}
VOICE_DEFAULTS = {"en": "en_US-lessac-low", "hi": "hi_IN-pratham-medium"}
PIPER_REPO = "rhasspy/piper-voices"
SESSIONS: dict[str, float] = {}
LOGIN_ATTEMPTS: dict[str, list[float]] = {}
STATE_LOCK = threading.Lock()
MODEL_JOBS: dict[str, dict[str, str | int]] = {}
MODEL_JOBS_LOCK = threading.Lock()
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
        connection.execute(
            "CREATE TABLE IF NOT EXISTS model_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_call_turns (
                recording_id TEXT NOT NULL,
                turn_index INTEGER NOT NULL,
                messages_json TEXT NOT NULL,
                response TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                error TEXT NOT NULL DEFAULT '',
                created_at REAL NOT NULL,
                PRIMARY KEY (recording_id, turn_index)
            )
            """
        )
        ai_turn_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(ai_call_turns)")
        }
        if "status" not in ai_turn_columns:
            connection.execute(
                "ALTER TABLE ai_call_turns ADD COLUMN status TEXT NOT NULL DEFAULT 'complete'"
            )
        if "error" not in ai_turn_columns:
            connection.execute(
                "ALTER TABLE ai_call_turns ADD COLUMN error TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_call_sessions (
                recording_id TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                started_at REAL NOT NULL,
                finished_at REAL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS ai_call_contexts (
                context_id TEXT PRIMARY KEY,
                prompt TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        connection.executemany(
            "INSERT OR IGNORE INTO model_settings(key, value) VALUES (?, ?)",
            {
                "llm_provider": "ollama",
                "ollama_model": OLLAMA_MODEL,
                "openrouter_model": "",
                "openrouter_api_key": "",
                "default_call_context": DEFAULT_AI_CALL_CONTEXT,
                "whisper_model": MODEL_NAME,
                "voice_en": VOICE_DEFAULTS["en"],
                "voice_hi": VOICE_DEFAULTS["hi"],
                "language_en_enabled": "true",
                "language_hi_enabled": "true",
            }.items(),
        )
        connection.execute(
            "UPDATE model_settings SET value = ? "
            "WHERE key = 'default_call_context' AND value = ?",
            (DEFAULT_AI_CALL_CONTEXT, PREVIOUS_DEFAULT_AI_CALL_CONTEXT),
        )


class LoginRequest(BaseModel):
    username: str
    password: str


class ModelSettingsRequest(BaseModel):
    llm_provider: str
    ollama_model: str
    openrouter_model: str = ""
    openrouter_api_key: str = ""
    clear_openrouter_api_key: bool = False
    whisper_model: str
    voice_en: str
    voice_hi: str
    language_en_enabled: bool = True
    language_hi_enabled: bool = True


class ModelDownloadRequest(BaseModel):
    model: str = Field(min_length=1, max_length=128)


class AICallContextRequest(BaseModel):
    context_id: UUID
    prompt: str = Field(min_length=1, max_length=4000)


class DefaultAICallContextRequest(BaseModel):
    default_context: str = Field(max_length=4000)


def read_model_settings() -> dict[str, str]:
    with connect_database() as connection:
        rows = connection.execute("SELECT key, value FROM model_settings").fetchall()
    return {row["key"]: row["value"] for row in rows}


def cleanup_expired_call_contexts() -> None:
    cutoff = time.time() - CALL_CONTEXT_TTL_SECONDS
    with connect_database() as connection:
        connection.execute("DELETE FROM ai_call_contexts WHERE created_at < ?", (cutoff,))


def update_model_job(job_id: str, **values: str | int) -> None:
    with MODEL_JOBS_LOCK:
        MODEL_JOBS[job_id].update(values)


def start_model_job(job_id: str, description: str, work) -> None:
    with MODEL_JOBS_LOCK:
        if MODEL_JOBS.get(job_id, {}).get("status") == "running":
            raise HTTPException(status_code=409, detail=f"{description} is already in progress")
        MODEL_JOBS[job_id] = {"status": "running", "message": "Starting"}

    def run() -> None:
        try:
            work(lambda message: update_model_job(job_id, message=message))
        except Exception as error:
            logger.exception("%s failed", description)
            update_model_job(job_id, status="failed", message=str(error)[:300])
        else:
            update_model_job(job_id, status="complete", message="Ready")

    threading.Thread(target=run, name=f"model-{job_id}", daemon=True).start()


def list_ollama_models() -> list[dict[str, object]]:
    try:
        with urlopen(f"{OLLAMA_URL}/api/tags", timeout=10) as response:
            models = json.load(response).get("models", [])
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=503, detail=f"Could not reach Ollama: {error}") from error
    return [
        {
            "name": model.get("name", ""),
            "size": model.get("size", 0),
            "modified_at": model.get("modified_at", ""),
        }
        for model in models
    ]


def encrypt_openrouter_key(api_key: str) -> str:
    if not MODEL_CONFIG_KEY:
        raise HTTPException(status_code=503, detail="Model key encryption is not configured; rerun setup-web.sh")
    try:
        return Fernet(MODEL_CONFIG_KEY.encode()).encrypt(api_key.encode()).decode()
    except (ValueError, TypeError) as error:
        raise HTTPException(status_code=500, detail="Model key encryption is misconfigured") from error


def piper_voice_path(voice_id: str) -> Path:
    _, voice_dir = VOICE_CATALOG[voice_id]
    return MODEL_ROOT / "piper" / voice_dir / f"{voice_id}.onnx"


def whisper_model_downloaded(model_name: str) -> bool:
    repo_name = {
        "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
    }.get(model_name, f"Systran/faster-whisper-{model_name}")
    cached_repo = Path(MODEL_DIR) / f"models--{repo_name.replace('/', '--')}" / "snapshots"
    return cached_repo.is_dir() and any(cached_repo.iterdir())


def download_whisper_model(model_name: str, update) -> None:
    update(f"Downloading Whisper {model_name}")
    download_model(model_name, cache_dir=MODEL_DIR)


def download_piper_voice(voice_id: str, update) -> None:
    _, voice_dir = VOICE_CATALOG[voice_id]
    local_dir = MODEL_ROOT / "piper"
    for extension in (".onnx", ".onnx.json"):
        update(f"Downloading {voice_id} {extension}")
        hf_hub_download(
            repo_id=PIPER_REPO,
            filename=f"{voice_dir}/{voice_id}{extension}",
            local_dir=local_dir,
        )


def download_ollama_model(model_name: str, update) -> None:
    request = URLRequest(
        f"{OLLAMA_URL}/api/pull",
        data=json.dumps({"name": model_name, "stream": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=1800) as response:
            for line in response:
                if not line.strip():
                    continue
                result = json.loads(line)
                if result.get("error"):
                    raise RuntimeError(result["error"])
                status_text = result.get("status", "Downloading")
                total = result.get("total")
                completed = result.get("completed")
                if total and completed is not None:
                    update(f"{status_text}: {completed * 100 // total}%")
                else:
                    update(status_text)
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Ollama model download failed: {error}") from error


def openrouter_free_models() -> list[dict[str, object]]:
    request = URLRequest(
        "https://openrouter.ai/api/v1/models",
        headers={"HTTP-Referer": "https://localhost", "X-Title": "Asterisk AI Lab"},
    )
    try:
        with urlopen(request, timeout=20) as response:
            entries = json.load(response).get("data", [])
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=502, detail=f"Could not load OpenRouter models: {error}") from error

    free_models = []
    for model in entries:
        pricing = model.get("pricing", {})
        try:
            is_free = Decimal(str(pricing.get("prompt", "1"))) == 0 and Decimal(
                str(pricing.get("completion", "1"))
            ) == 0
        except InvalidOperation:
            continue
        if not is_free or not model.get("id"):
            continue
        free_models.append(
            {
                "id": model["id"],
                "name": model.get("name", model["id"]),
                "context_length": model.get("context_length"),
            }
        )
    return sorted(free_models, key=lambda model: str(model["name"]).lower())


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
    active_model_name: str | None = None
    while True:
        try:
            cleanup_expired_call_contexts()
            requested_model = read_model_settings().get("whisper_model", MODEL_NAME)
            if model is None or requested_model != active_model_name:
                logger.info("Loading CPU transcription model %s", requested_model)
                model = WhisperModel(
                    requested_model,
                    device="cpu",
                    compute_type="int8",
                    download_root=MODEL_DIR,
                    cpu_threads=max(1, int(os.getenv("CPU_THREADS", str(os.cpu_count() or 1)))),
                )
                active_model_name = requested_model
                logger.info("Transcription model %s is ready", active_model_name)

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
            active_model_name = None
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


@app.post("/api/call-context", status_code=status.HTTP_201_CREATED)
def create_ai_call_context(
    request: AICallContextRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str | int]:
    prompt = request.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="Enter AI context or leave the field empty")

    now = time.time()
    with connect_database() as connection:
        connection.execute(
            "DELETE FROM ai_call_contexts WHERE created_at < ?",
            (now - CALL_CONTEXT_TTL_SECONDS,),
        )
        connection.execute(
            "INSERT OR REPLACE INTO ai_call_contexts(context_id, prompt, created_at) VALUES (?, ?, ?)",
            (request.context_id.hex, prompt, now),
        )
    return {"context_id": str(request.context_id), "expires_in": CALL_CONTEXT_TTL_SECONDS}


@app.get("/api/call-context/default")
def get_default_ai_call_context(
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str]:
    settings = read_model_settings()
    return {
        "default_context": settings.get("default_call_context", DEFAULT_AI_CALL_CONTEXT)
    }


@app.put("/api/call-context/default")
def save_default_ai_call_context(
    request: DefaultAICallContextRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str]:
    default_context = request.default_context.strip()
    with connect_database() as connection:
        connection.execute(
            "INSERT INTO model_settings(key, value) VALUES ('default_call_context', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (default_context,),
        )
    return {"default_context": default_context}


@app.get("/api/models/settings")
def get_model_settings(_: Annotated[str, Depends(require_session)]) -> dict[str, object]:
    settings = read_model_settings()
    public_settings = {
        key: value for key, value in settings.items() if key != "openrouter_api_key"
    }
    public_settings["openrouter_api_key_configured"] = bool(
        settings.get("openrouter_api_key")
    )
    public_settings["language_en_enabled"] = (
        settings.get("language_en_enabled", "true").lower() == "true"
    )
    public_settings["language_hi_enabled"] = (
        settings.get("language_hi_enabled", "true").lower() == "true"
    )
    with MODEL_JOBS_LOCK:
        jobs = {job_id: dict(job) for job_id, job in MODEL_JOBS.items()}
    voices = {
        language: [
            {
                "id": voice_id,
                "installed": piper_voice_path(voice_id).is_file(),
            }
            for voice_id, (voice_language, _) in VOICE_CATALOG.items()
            if voice_language == language
        ]
        for language in ("en", "hi")
    }
    return {
        "settings": public_settings,
        "ollama_models": list_ollama_models(),
        "whisper_models": [
            {"name": model, "installed": whisper_model_downloaded(model)}
            for model in WHISPER_MODELS
        ],
        "voices": voices,
        "jobs": jobs,
    }


@app.get("/api/models/openrouter/free")
def get_openrouter_free_models(
    _: Annotated[str, Depends(require_session)],
) -> dict[str, list[dict[str, object]]]:
    return {"models": openrouter_free_models()}


@app.put("/api/models/settings")
def save_model_settings(
    request: ModelSettingsRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, object]:
    if request.llm_provider not in {"ollama", "openrouter"}:
        raise HTTPException(status_code=422, detail="Choose Ollama or OpenRouter")
    if not MODEL_NAME_PATTERN.fullmatch(request.ollama_model):
        raise HTTPException(status_code=422, detail="Invalid Ollama model name")
    if request.whisper_model not in WHISPER_MODELS:
        raise HTTPException(status_code=422, detail="Choose a supported Whisper model")
    if request.voice_en not in VOICE_CATALOG or VOICE_CATALOG[request.voice_en][0] != "en":
        raise HTTPException(status_code=422, detail="Choose a supported English voice")
    if request.voice_hi not in VOICE_CATALOG or VOICE_CATALOG[request.voice_hi][0] != "hi":
        raise HTTPException(status_code=422, detail="Choose a supported Hindi voice")
    if not request.language_en_enabled and not request.language_hi_enabled:
        raise HTTPException(status_code=422, detail="Enable at least one AI response language")
    if request.openrouter_model and not MODEL_NAME_PATTERN.fullmatch(request.openrouter_model):
        raise HTTPException(status_code=422, detail="Invalid OpenRouter model ID")
    if request.openrouter_api_key and request.clear_openrouter_api_key:
        raise HTTPException(status_code=422, detail="Choose whether to replace or clear the OpenRouter key")

    if request.llm_provider == "ollama":
        installed = {model["name"] for model in list_ollama_models()}
        if request.ollama_model not in installed:
            raise HTTPException(status_code=400, detail="Pull this Ollama model before selecting it")
    else:
        if not request.openrouter_model:
            raise HTTPException(status_code=422, detail="Choose a free OpenRouter model")
        free_model_ids = {model["id"] for model in openrouter_free_models()}
        if request.openrouter_model not in free_model_ids:
            raise HTTPException(status_code=400, detail="Choose a currently free OpenRouter model")

    current = read_model_settings()
    encrypted_key = current.get("openrouter_api_key", "")
    if request.clear_openrouter_api_key:
        encrypted_key = ""
    elif request.openrouter_api_key:
        if len(request.openrouter_api_key) > 512:
            raise HTTPException(status_code=422, detail="OpenRouter API key is too long")
        encrypted_key = encrypt_openrouter_key(request.openrouter_api_key.strip())
    if request.llm_provider == "openrouter" and not encrypted_key:
        raise HTTPException(status_code=422, detail="Add an OpenRouter API key before enabling that provider")

    values = {
        "llm_provider": request.llm_provider,
        "ollama_model": request.ollama_model,
        "openrouter_model": request.openrouter_model,
        "openrouter_api_key": encrypted_key,
        "whisper_model": request.whisper_model,
        "voice_en": request.voice_en,
        "voice_hi": request.voice_hi,
        "language_en_enabled": str(request.language_en_enabled).lower(),
        "language_hi_enabled": str(request.language_hi_enabled).lower(),
    }
    with connect_database() as connection:
        connection.executemany(
            "INSERT INTO model_settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            values.items(),
        )
    return {
        "settings": {
            **{
                key: value
                for key, value in values.items()
                if key not in {"openrouter_api_key", "language_en_enabled", "language_hi_enabled"}
            },
            "language_en_enabled": request.language_en_enabled,
            "language_hi_enabled": request.language_hi_enabled,
            "openrouter_api_key_configured": bool(encrypted_key),
        }
    }


@app.post("/api/models/pull/ollama", status_code=status.HTTP_202_ACCEPTED)
def pull_ollama(
    request: ModelDownloadRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str]:
    if not MODEL_NAME_PATTERN.fullmatch(request.model):
        raise HTTPException(status_code=422, detail="Invalid Ollama model name")
    job_id = f"ollama:{request.model}"
    start_model_job(
        job_id,
        f"Ollama pull for {request.model}",
        lambda update: download_ollama_model(request.model, update),
    )
    return {"job_id": job_id, "status": "started"}


@app.post("/api/models/pull/whisper", status_code=status.HTTP_202_ACCEPTED)
def pull_whisper(
    request: ModelDownloadRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str]:
    if request.model not in WHISPER_MODELS:
        raise HTTPException(status_code=422, detail="Choose a supported Whisper model")
    job_id = f"whisper:{request.model}"
    start_model_job(
        job_id,
        f"Whisper download for {request.model}",
        lambda update: download_whisper_model(request.model, update),
    )
    return {"job_id": job_id, "status": "started"}


@app.post("/api/models/pull/voice", status_code=status.HTTP_202_ACCEPTED)
def pull_voice(
    request: ModelDownloadRequest,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, str]:
    if request.model not in VOICE_CATALOG:
        raise HTTPException(status_code=422, detail="Choose a supported Piper voice")
    job_id = f"voice:{request.model}"
    start_model_job(
        job_id,
        f"Piper voice download for {request.model}",
        lambda update: download_piper_voice(request.model, update),
    )
    return {"job_id": job_id, "status": "started"}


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


@app.get("/api/recordings/{recording_id}/ai-log")
def get_recording_ai_log(
    recording_id: str,
    _: Annotated[str, Depends(require_session)],
) -> dict[str, object]:
    if not RECORDING_ID_PATTERN.fullmatch(recording_id):
        raise HTTPException(status_code=404, detail="Recording not found")
    path = RECORDINGS_DIR / f"{recording_id}.wav"
    is_ai_call_id = AI_CALL_ID_PATTERN.fullmatch(recording_id) is not None
    if not path.is_file() and not is_ai_call_id:
        raise HTTPException(status_code=404, detail="Recording not found")

    with connect_database() as connection:
        rows = connection.execute(
            "SELECT turn_index, messages_json, response, status, error, created_at "
            "FROM ai_call_turns WHERE recording_id = ? ORDER BY turn_index",
            (recording_id,),
        ).fetchall()
        call = connection.execute(
            "SELECT status FROM ai_call_sessions WHERE recording_id = ?",
            (recording_id,),
        ).fetchone()
    call_status = call["status"] if call else (
        "completed" if path.with_suffix(".done").is_file() else "waiting"
    )
    return {
        "call_status": call_status,
        "turns": [
            {
                "turn_index": row["turn_index"],
                "messages": json.loads(row["messages_json"]),
                "response": row["response"],
                "status": row["status"],
                "error": row["error"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    }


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
