import audioop
import json
import logging
import os
import queue
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
import webrtcvad
from cryptography.fernet import Fernet, InvalidToken
from faster_whisper import WhisperModel
from huggingface_hub import hf_hub_download

from audiosocket import encode_message, recv_message


SAMPLE_RATE = 8000
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "/data/calls.sqlite3"))
MODEL_CONFIG_KEY = os.getenv("MODEL_CONFIG_KEY", "")
FRAME_BYTES = 320
SILENCE_FRAMES = 45
MIN_SPEECH_FRAMES = 12
MAX_SPEECH_FRAMES = 1200
VOICE_REPO = "rhasspy/piper-voices"
VOICE_CATALOG = {
    "en_US-lessac-low": "en/en_US/lessac/low",
    "en_US-amy-low": "en/en_US/amy/low",
    "en_US-ryan-low": "en/en_US/ryan/low",
    "hi_IN-pratham-medium": "hi/hi_IN/pratham/medium",
    "hi_IN-priyamvada-medium": "hi/hi_IN/priyamvada/medium",
    "hi_IN-rohan-medium": "hi/hi_IN/rohan/medium",
}
VOICE_DEFAULTS = {"en": "en_US-lessac-low", "hi": "hi_IN-pratham-medium"}
FILLER_TEXT = {
    "en": "One moment, please.",
    "hi": "एक क्षण, कृपया।",
}
CALL_CONTEXT_TTL_SECONDS = 5 * 60
RESPONSE_LANGUAGE_SETTING_KEYS = {
    "en": "language_en_enabled",
    "hi": "language_hi_enabled",
}
SYSTEM_PROMPT = (
    "You are a concise, helpful phone assistant. For English speech, reply in "
    "English. Speak naturally in one or two short sentences. "
    "Do not use markdown, lists, emojis, or stage directions."
)

logger = logging.getLogger("ai-bot")


def download_voice(model_dir: Path, voice: str) -> Path:
    voice_dir = VOICE_CATALOG[voice]
    local_dir = model_dir / "piper"
    for extension in (".onnx", ".onnx.json"):
        hf_hub_download(
            repo_id=VOICE_REPO,
            filename=f"{voice_dir}/{voice}{extension}",
            local_dir=local_dir,
        )
    return local_dir / voice_dir / f"{voice}.onnx"


def read_model_settings() -> dict[str, str]:
    try:
        with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
            rows = connection.execute("SELECT key, value FROM model_settings").fetchall()
    except sqlite3.OperationalError as error:
        if "no such table" in str(error):
            return {}
        raise
    return {key: value for key, value in rows}


def start_ai_call(recording_id: str) -> None:
    now = time.time()
    with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
        connection.execute(
            """
            INSERT INTO ai_call_sessions(recording_id, status, started_at, finished_at)
            VALUES (?, 'active', ?, NULL)
            ON CONFLICT(recording_id) DO UPDATE SET
                status = 'active',
                started_at = excluded.started_at,
                finished_at = NULL
            """,
            (recording_id, now),
        )


def finish_ai_call(recording_id: str) -> None:
    with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
        connection.execute(
            "UPDATE ai_call_sessions SET status = 'completed', finished_at = ? "
            "WHERE recording_id = ?",
            (time.time(), recording_id),
        )


def store_ai_prompt(
    recording_id: str,
    turn_index: int,
    messages: list[dict[str, str]],
) -> None:
    with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
        connection.execute(
            """
            INSERT INTO ai_call_turns(
                recording_id, turn_index, messages_json, response, status, error, created_at
            ) VALUES (?, ?, ?, '', 'pending', '', ?)
            """,
            (
                recording_id,
                turn_index,
                json.dumps(messages, ensure_ascii=False),
                time.time(),
            ),
        )


def complete_ai_turn(recording_id: str, turn_index: int, response: str) -> None:
    with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
        connection.execute(
            "UPDATE ai_call_turns SET response = ?, status = 'complete', error = '' "
            "WHERE recording_id = ? AND turn_index = ?",
            (response, recording_id, turn_index),
        )


def fail_ai_turn(recording_id: str, turn_index: int, error: str) -> None:
    with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
        connection.execute(
            "UPDATE ai_call_turns SET status = 'failed', error = ? "
            "WHERE recording_id = ? AND turn_index = ? AND status = 'pending'",
            (error[:500], recording_id, turn_index),
        )


def enabled_response_languages(settings: dict[str, str]) -> list[str]:
    enabled = [
        language
        for language, setting in RESPONSE_LANGUAGE_SETTING_KEYS.items()
        if settings.get(setting, "true").lower() == "true"
    ]
    if not enabled:
        raise RuntimeError("Enable at least one AI response language")
    return enabled


def select_voice_language(
    settings: dict[str, str],
    detected_language: str,
    reply: str,
) -> str:
    enabled_languages = enabled_response_languages(settings)
    if len(enabled_languages) == 1:
        return enabled_languages[0]
    has_hindi_script = any("\u0900" <= char <= "\u097f" for char in reply)
    return "hi" if detected_language == "hi" or has_hindi_script else "en"


def consume_ai_call_context(context_id: str) -> str:
    cutoff = time.time() - CALL_CONTEXT_TTL_SECONDS
    try:
        with sqlite3.connect(DATABASE_PATH, timeout=10) as connection:
            connection.execute("DELETE FROM ai_call_contexts WHERE created_at < ?", (cutoff,))
            row = connection.execute(
                "SELECT prompt FROM ai_call_contexts WHERE context_id = ?",
                (context_id,),
            ).fetchone()
            if row:
                connection.execute(
                    "DELETE FROM ai_call_contexts WHERE context_id = ?",
                    (context_id,),
                )
    except sqlite3.OperationalError as error:
        if "no such table: ai_call_contexts" in str(error):
            return ""
        raise
    return row[0] if row else ""


def decrypt_openrouter_key(settings: dict[str, str]) -> str:
    encrypted_key = settings.get("openrouter_api_key", "")
    if not encrypted_key:
        raise RuntimeError("OpenRouter is selected but no API key is saved")
    if not MODEL_CONFIG_KEY:
        raise RuntimeError("OpenRouter key decryption is not configured")
    try:
        return Fernet(MODEL_CONFIG_KEY.encode()).decrypt(encrypted_key.encode()).decode()
    except (InvalidToken, ValueError) as error:
        raise RuntimeError("Could not decrypt the saved OpenRouter API key") from error


def ensure_ollama_model(base_url: str, model: str) -> None:
    deadline = time.monotonic() + 300
    while True:
        try:
            with urlopen(f"{base_url}/api/tags", timeout=3) as response:
                available = json.load(response).get("models", [])
            break
        except (TimeoutError, URLError) as error:
            if time.monotonic() >= deadline:
                raise RuntimeError("Ollama did not become ready within 5 minutes") from error
            time.sleep(2)

    if any(item.get("name") == model for item in available):
        logger.info("Ollama model %s is already available", model)
        return

    logger.info("Downloading local Ollama model %s", model)
    request = Request(
        f"{base_url}/api/pull",
        data=json.dumps({"name": model, "stream": True}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=1800) as response:
        last_status = None
        for line in response:
            if not line.strip():
                continue
            progress = json.loads(line)
            if progress.get("error"):
                raise RuntimeError(f"Ollama model download failed: {progress['error']}")
            status = progress.get("status")
            if status != last_status:
                logger.info("Ollama model download: %s", status)
                last_status = status
    logger.info("Ollama model %s is ready", model)


def synthesize(text: str, voice: str, model_dir: Path) -> bytes:
    if voice not in VOICE_CATALOG:
        raise ValueError(f"Unsupported Piper voice: {voice}")
    model_path = download_voice(model_dir, voice)
    with tempfile.TemporaryDirectory() as temp_dir:
        output_path = Path(temp_dir) / "reply.wav"
        subprocess.run(
            [
                "piper",
                "--model",
                str(model_path),
                "--output_file",
                str(output_path),
            ],
            input=text,
            text=True,
            stdout=subprocess.DEVNULL,
            check=True,
            timeout=90,
        )

        with wave.open(str(output_path), "rb") as audio_file:
            channels = audio_file.getnchannels()
            sample_width = audio_file.getsampwidth()
            sample_rate = audio_file.getframerate()
            audio = audio_file.readframes(audio_file.getnframes())

    if channels != 1 or sample_width != 2:
        raise RuntimeError("Piper must produce mono 16-bit PCM audio")
    if sample_rate != SAMPLE_RATE:
        audio, _ = audioop.ratecv(audio, sample_width, channels, sample_rate, SAMPLE_RATE, None)
    return audio


def transcribe(asr: WhisperModel, audio: bytes) -> tuple[str, str]:
    audio_16k, _ = audioop.ratecv(audio, 2, 1, SAMPLE_RATE, 16000, None)
    samples = np.frombuffer(audio_16k, dtype="<i2").astype(np.float32) / 32768.0
    segments, metadata = asr.transcribe(
        samples,
        beam_size=1,
        condition_on_previous_text=False,
        vad_filter=False,
    )
    text = " ".join(segment.text.strip() for segment in segments).strip()
    return text, metadata.language


def generate_reply(
    base_url: str,
    settings: dict[str, str],
    history: list[dict[str, str]],
    transcript: str,
    *,
    on_prompt: Callable[[list[dict[str, str]]], None] | None = None,
) -> tuple[str, list[dict[str, str]]]:
    system_prompt = SYSTEM_PROMPT
    enabled_languages = enabled_response_languages(settings)
    if len(enabled_languages) == 1:
        language_name = {"en": "English", "hi": "Hindi"}[enabled_languages[0]]
        system_prompt += (
            f"\nOnly {language_name} responses are enabled. Always reply in "
            f"{language_name}, even if the caller speaks another language. "
            f"If needed, politely ask the caller to continue in {language_name}."
        )
    call_context = settings.get("call_context", "").strip()
    if call_context:
        system_prompt += f"\n\nContext for this call:\n{call_context}"
    messages = [{"role": "system", "content": system_prompt}, *history]
    messages.append({"role": "user", "content": transcript})
    provider = settings.get("llm_provider", "ollama")
    if provider == "openrouter":
        request = Request(
            "https://openrouter.ai/api/v1/chat/completions",
            data=json.dumps(
                {
                    "model": settings.get("openrouter_model", ""),
                    "messages": messages,
                    "stream": False,
                    "max_tokens": 100,
                    "temperature": 0.4,
                }
            ).encode(),
            headers={
                "Authorization": f"Bearer {decrypt_openrouter_key(settings)}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://localhost",
                "X-Title": "Asterisk AI Lab",
            },
            method="POST",
        )
    elif provider == "ollama":
        model = settings.get("ollama_model", os.getenv("OLLAMA_MODEL", "qwen3:0.6b"))
        request = Request(
            f"{base_url}/api/chat",
            data=json.dumps(
                {
                    "model": model,
                    "messages": messages,
                    "stream": False,
                    "think": False,
                    "keep_alive": "15m",
                    "options": {"num_ctx": 2048, "num_predict": 100, "temperature": 0.4},
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
    else:
        raise RuntimeError(f"Unsupported language-model provider: {provider}")
    if on_prompt is not None:
        on_prompt(messages)
    with urlopen(request, timeout=120) as response:
        result = json.load(response)
    if provider == "openrouter":
        choices = result.get("choices", [])
        answer = choices[0].get("message", {}).get("content", "").strip() if choices else ""
    else:
        answer = result.get("message", {}).get("content", "").strip()
    if not answer:
        raise RuntimeError(f"{provider} returned an empty reply")

    history.extend(
        [
            {"role": "user", "content": transcript},
            {"role": "assistant", "content": answer},
        ]
    )
    del history[:-8]
    return answer, messages


def send_audio(connection: socket.socket, audio: bytes) -> None:
    for offset in range(0, len(audio), FRAME_BYTES):
        frame = audio[offset : offset + FRAME_BYTES]
        connection.sendall(encode_message(0x10, frame))
        time.sleep(len(frame) / (SAMPLE_RATE * 2))


def get_filler_audio(
    language: str,
    voice: str,
    model_dir: Path,
    cache: dict[str, bytes],
    cache_lock: threading.Lock,
) -> bytes:
    with cache_lock:
        audio = cache.get(voice)
        if audio is None:
            audio = synthesize(FILLER_TEXT[language], voice, model_dir)
            cache[voice] = audio
        return audio


def wait_for_reply_with_filler(
    future: Future[tuple[str, list[dict[str, str]]]],
    connection: socket.socket,
    filler_audio: Callable[[], bytes],
) -> tuple[str, list[dict[str, str]]]:
    try:
        return future.result(timeout=1.0)
    except FutureTimeoutError:
        if future.done() and future.exception() is not None:
            return future.result()
        try:
            send_audio(connection, filler_audio())
        except (
            HTTPError,
            URLError,
            RuntimeError,
            ValueError,
            OSError,
            subprocess.SubprocessError,
        ):
            logger.exception("Could not play AI response filler")
        return future.result()


def enqueue_utterance(utterances: queue.Queue[bytes], audio: bytearray) -> None:
    if len(audio) < MIN_SPEECH_FRAMES * FRAME_BYTES:
        return
    try:
        utterances.put_nowait(bytes(audio))
    except queue.Full:
        logger.warning("Dropping a caller utterance because the processing queue is full")


def receive_call_audio(
    connection: socket.socket,
    utterances: queue.Queue[bytes],
    finished: threading.Event,
) -> None:
    audio_buffer = bytearray()
    preroll: deque[bytes] = deque(maxlen=15)
    speech = bytearray()
    speech_frames = 0
    silent_frames = 0
    vad = webrtcvad.Vad(2)

    try:
        while True:
            message = recv_message(connection)
            if message is None or message[0] == 0x00:
                break
            message_type, payload = message
            if message_type != 0x10:
                continue

            audio_buffer.extend(payload)
            while len(audio_buffer) >= FRAME_BYTES:
                frame = bytes(audio_buffer[:FRAME_BYTES])
                del audio_buffer[:FRAME_BYTES]
                voiced = vad.is_speech(frame, SAMPLE_RATE)

                if not speech:
                    if voiced:
                        speech.extend(b"".join(preroll))
                        speech.extend(frame)
                        speech_frames = len(preroll) + 1
                        silent_frames = 0
                    else:
                        preroll.append(frame)
                    continue

                speech.extend(frame)
                speech_frames += 1
                silent_frames = 0 if voiced else silent_frames + 1
                if silent_frames >= SILENCE_FRAMES or speech_frames >= MAX_SPEECH_FRAMES:
                    enqueue_utterance(utterances, speech)
                    speech.clear()
                    preroll.clear()
                    speech_frames = 0
                    silent_frames = 0
    except ValueError as error:
        logger.warning("Rejected invalid AudioSocket connection: %s", error)
    except (ConnectionError, OSError) as error:
        logger.info("AudioSocket input closed: %s", error)
    finally:
        enqueue_utterance(utterances, speech)
        finished.set()


def handle_call(
    connection: socket.socket,
    remote_address: tuple[str, int],
    asr_state: dict[str, object],
    asr_lock: threading.Lock,
    base_url: str,
    model_dir: Path,
    filler_audio_cache: dict[str, bytes],
    filler_audio_lock: threading.Lock,
) -> None:
    logger.info("Accepted AudioSocket connection from %s:%d", *remote_address)
    try:
        message = recv_message(connection)
        if message is None or message[0] != 0x01 or len(message[1]) != 16:
            raise ValueError("AudioSocket did not send a valid UUID frame")
        call_uuid = uuid.UUID(bytes=message[1])
    except ValueError as error:
        logger.warning("Rejected invalid AudioSocket connection: %s", error)
        connection.close()
        return
    except (ConnectionError, OSError) as error:
        logger.info("AudioSocket input closed before call UUID: %s", error)
        connection.close()
        return
    logger.info("AudioSocket call started: %s", call_uuid)
    try:
        start_ai_call(str(call_uuid))
    except sqlite3.Error:
        logger.exception("Could not mark AI call %s as active", call_uuid)

    utterances: queue.Queue[bytes] = queue.Queue(maxsize=2)
    finished = threading.Event()
    reader = threading.Thread(
        target=receive_call_audio,
        args=(connection, utterances, finished),
        daemon=True,
    )
    reader.start()
    history: list[dict[str, str]] = []
    turn_index = 0

    try:
        call_context = consume_ai_call_context(call_uuid.hex)
        while not finished.is_set() or not utterances.empty():
            try:
                audio = utterances.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                prompt_saved = False
                current_turn_index: int | None = None
                settings = read_model_settings()
                if call_context:
                    settings["call_context"] = call_context
                speech_model = settings.get("whisper_model", os.getenv("WHISPER_MODEL", "tiny"))
                with asr_lock:
                    if speech_model != asr_state["name"]:
                        logger.info("Switching CPU speech-recognition model to %s", speech_model)
                        asr_state["model"] = WhisperModel(
                            speech_model,
                            device="cpu",
                            compute_type="int8",
                            cpu_threads=max(1, int(os.getenv("CPU_THREADS", str(os.cpu_count() or 1)))),
                            download_root=str(model_dir / "whisper"),
                        )
                        asr_state["name"] = speech_model
                    transcript, language = transcribe(asr_state["model"], audio)
                if not transcript:
                    continue
                logger.info("Caller said (%s): %s", language, transcript)

                turn_index += 1
                current_turn_index = turn_index

                def persist_prompt(messages: list[dict[str, str]]) -> None:
                    nonlocal prompt_saved
                    try:
                        store_ai_prompt(str(call_uuid), turn_index, messages)
                        prompt_saved = True
                    except sqlite3.Error:
                        logger.exception("Could not store AI prompt for call %s", call_uuid)

                filler_language = select_voice_language(settings, language, "")
                filler_voice = settings.get(
                    f"voice_{filler_language}",
                    VOICE_DEFAULTS[filler_language],
                )
                with ThreadPoolExecutor(max_workers=1) as executor:
                    reply_future = executor.submit(
                        generate_reply,
                        base_url,
                        settings,
                        history,
                        transcript,
                        on_prompt=persist_prompt,
                    )
                    reply, _ = wait_for_reply_with_filler(
                        reply_future,
                        connection,
                        lambda: get_filler_audio(
                            filler_language,
                            filler_voice,
                            model_dir,
                            filler_audio_cache,
                            filler_audio_lock,
                        ),
                    )
                logger.info("AI reply: %s", reply)
                try:
                    complete_ai_turn(str(call_uuid), turn_index, reply)
                except sqlite3.Error:
                    logger.exception("Could not store AI response for call %s", call_uuid)
                prompt_saved = False
                voice_language = select_voice_language(settings, language, reply)
                voice = settings.get(f"voice_{voice_language}", VOICE_DEFAULTS[voice_language])
                send_audio(connection, synthesize(reply, voice, model_dir))
            except (
                HTTPError,
                URLError,
                TimeoutError,
                RuntimeError,
                ValueError,
                OSError,
                sqlite3.Error,
                subprocess.SubprocessError,
            ) as error:
                if prompt_saved and current_turn_index is not None:
                    try:
                        fail_ai_turn(str(call_uuid), current_turn_index, str(error))
                    except sqlite3.Error:
                        logger.exception("Could not mark AI turn failed for call %s", call_uuid)
                logger.exception("Failed to process a caller utterance")
    finally:
        try:
            finish_ai_call(str(call_uuid))
        except sqlite3.Error:
            logger.exception("Could not mark AI call %s completed", call_uuid)
        connection.close()
        reader.join(timeout=1)
        logger.info("AudioSocket call finished")


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    model_dir = Path(os.getenv("MODEL_DIR", "/models"))
    model_dir.mkdir(parents=True, exist_ok=True)
    base_url = os.getenv("OLLAMA_URL", "http://ollama:11434").rstrip("/")
    settings = read_model_settings()
    enabled_languages = enabled_response_languages(settings)
    llm_model = settings.get("ollama_model", os.getenv("OLLAMA_MODEL", "qwen3:0.6b"))
    speech_model = settings.get("whisper_model", os.getenv("WHISPER_MODEL", "tiny"))

    if settings.get("llm_provider", "ollama") == "ollama":
        ensure_ollama_model(base_url, llm_model)
    logger.info("Loading CPU speech-recognition model %s", speech_model)
    asr = WhisperModel(
        speech_model,
        device="cpu",
        compute_type="int8",
        cpu_threads=max(1, int(os.getenv("CPU_THREADS", str(os.cpu_count() or 1)))),
        download_root=str(model_dir / "whisper"),
    )
    asr_state: dict[str, object] = {"model": asr, "name": speech_model}
    asr_lock = threading.Lock()
    filler_audio_cache: dict[str, bytes] = {}
    for language in enabled_languages:
        voice = settings.get(f"voice_{language}", VOICE_DEFAULTS[language])
        download_voice(model_dir, voice)
        filler_audio_cache[voice] = synthesize(
            FILLER_TEXT[language],
            voice,
            model_dir,
        )
    filler_audio_lock = threading.Lock()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", 9092))
        server.listen(16)
        logger.info("AI bot ready; listening on 0.0.0.0:9092")

        while True:
            connection, remote_address = server.accept()
            worker = threading.Thread(
                target=handle_call,
                args=(
                    connection,
                    remote_address,
                    asr_state,
                    asr_lock,
                    base_url,
                    model_dir,
                    filler_audio_cache,
                    filler_audio_lock,
                ),
                daemon=True,
            )
            worker.start()


if __name__ == "__main__":
    main()
