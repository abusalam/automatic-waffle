import audioop
import json
import logging
import os
import queue
import socket
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import numpy as np
import webrtcvad
from faster_whisper import WhisperModel
from huggingface_hub import hf_hub_download

from audiosocket import encode_message, recv_message


SAMPLE_RATE = 8000
FRAME_BYTES = 320
SILENCE_FRAMES = 45
MIN_SPEECH_FRAMES = 12
MAX_SPEECH_FRAMES = 1200
VOICE_REPO = "rhasspy/piper-voices"
SYSTEM_PROMPT = (
    "You are a concise, helpful phone assistant. For English speech, reply in "
    "English. For Hindi or Hinglish speech, including Hindi transcribed in "
    "Latin letters, reply in natural Hindi written in Devanagari, never "
    "transliterated. Speak naturally in one or two short sentences. "
    "Do not use markdown, lists, emojis, or stage directions."
)

logger = logging.getLogger("ai-bot")


def download_voice(model_dir: Path, language: str) -> Path:
    if language == "hi":
        voice = "hi_IN-pratham-medium"
        voice_dir = "hi/hi_IN/pratham/medium"
    else:
        voice = "en_US-lessac-low"
        voice_dir = "en/en_US/lessac/low"

    local_dir = model_dir / "piper"
    for extension in (".onnx", ".onnx.json"):
        hf_hub_download(
            repo_id=VOICE_REPO,
            filename=f"{voice_dir}/{voice}{extension}",
            local_dir=local_dir,
        )
    return local_dir / voice_dir / f"{voice}.onnx"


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


def synthesize(text: str, language: str, model_dir: Path) -> bytes:
    model_path = download_voice(model_dir, language)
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
    model: str,
    history: list[dict[str, str]],
    transcript: str,
) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, *history]
    messages.append({"role": "user", "content": transcript})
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
    with urlopen(request, timeout=120) as response:
        result = json.load(response)
    answer = result.get("message", {}).get("content", "").strip()
    if not answer:
        raise RuntimeError("Ollama returned an empty reply")

    history.extend(
        [
            {"role": "user", "content": transcript},
            {"role": "assistant", "content": answer},
        ]
    )
    del history[:-8]
    return answer


def send_audio(connection: socket.socket, audio: bytes) -> None:
    for offset in range(0, len(audio), FRAME_BYTES):
        frame = audio[offset : offset + FRAME_BYTES]
        connection.sendall(encode_message(0x10, frame))
        time.sleep(len(frame) / (SAMPLE_RATE * 2))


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
        message = recv_message(connection)
        if message is None or message[0] != 0x01 or len(message[1]) != 16:
            raise ValueError("AudioSocket did not send a valid UUID frame")
        logger.info("AudioSocket call started: %s", uuid.UUID(bytes=message[1]))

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
    asr: WhisperModel,
    asr_lock: threading.Semaphore,
    base_url: str,
    model: str,
    model_dir: Path,
) -> None:
    logger.info("Accepted AudioSocket connection from %s:%d", *remote_address)
    utterances: queue.Queue[bytes] = queue.Queue(maxsize=2)
    finished = threading.Event()
    reader = threading.Thread(
        target=receive_call_audio,
        args=(connection, utterances, finished),
        daemon=True,
    )
    reader.start()
    history: list[dict[str, str]] = []

    try:
        while not finished.is_set() or not utterances.empty():
            try:
                audio = utterances.get(timeout=0.5)
            except queue.Empty:
                continue

            try:
                with asr_lock:
                    transcript, language = transcribe(asr, audio)
                if not transcript:
                    continue
                logger.info("Caller said (%s): %s", language, transcript)
                reply = generate_reply(base_url, model, history, transcript)
                logger.info("AI reply: %s", reply)
                has_hindi_script = any("\u0900" <= char <= "\u097f" for char in reply)
                voice_language = "hi" if language == "hi" or has_hindi_script else "en"
                send_audio(connection, synthesize(reply, voice_language, model_dir))
            except (HTTPError, URLError, TimeoutError, RuntimeError, ValueError, OSError, subprocess.SubprocessError):
                logger.exception("Failed to process a caller utterance")
    finally:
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
    llm_model = os.getenv("OLLAMA_MODEL", "qwen3:0.6b")
    speech_model = os.getenv("WHISPER_MODEL", "tiny")

    ensure_ollama_model(base_url, llm_model)
    logger.info("Loading CPU speech-recognition model %s", speech_model)
    asr = WhisperModel(
        speech_model,
        device="cpu",
        compute_type="int8",
        cpu_threads=max(1, int(os.getenv("CPU_THREADS", str(os.cpu_count() or 1)))),
        download_root=str(model_dir / "whisper"),
    )
    asr_lock = threading.Semaphore(1)
    download_voice(model_dir, "en")
    download_voice(model_dir, "hi")

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", 9092))
        server.listen(16)
        logger.info("AI bot ready; listening on 0.0.0.0:9092")

        while True:
            connection, remote_address = server.accept()
            worker = threading.Thread(
                target=handle_call,
                args=(connection, remote_address, asr, asr_lock, base_url, llm_model, model_dir),
                daemon=True,
            )
            worker.start()


if __name__ == "__main__":
    main()
