# Project Context

## Purpose and current scope

This repository is a local-network Asterisk SIP-to-AI lab. It combines a
traditional SIP PBX, a CPU-hosted English/Hindi voice bot, and a browser-based
phone and call-recordings dashboard. It is intended for testing on a trusted
LAN, not production deployment.

The browser phone registers as SIP extension `1003`. It can call configured
PBX extensions. Calls to ordinary extensions (for example, `1001` or `1002`)
are intended to transfer automatically to the AI assistant at `2000` after
the called device answers. Those handoff calls use receive-only WebRTC audio,
so a browser microphone is not needed. Direct calls to `2000`, the `1999`
echo test, and answering calls in the browser still require a microphone.

There is no SIP trunk or outbound PSTN route configured. Entering an external
telephone number in the UI will not place a public-network call.

## Services and call flow

Docker Compose defines four services:

- **`asterisk`** — Asterisk PBX using host networking. Its configuration is
  mounted read-only from `config/`; recordings are stored in a named volume.
- **`ollama`** — Local model server; model files persist in the
  `ollama-models` volume. Cloud features are disabled.
- **`ai-bot`** — Python AudioSocket service. It uses CPU Whisper (`tiny`) for
  speech recognition, Ollama (`qwen3:0.6b`) for responses, and Piper voices
  for synthesized English/Hindi audio. Model files persist in `ai-models`.
- **`web-ui`** — FastAPI service serving the Vite-built dashboard over HTTPS.
  It reads recordings, transcribes completed WAV files, and stores dashboard
  metadata in the `call-data` volume.

Typical AI call path:

1. A SIP device calls extension `2000` in the `ai-lab` dialplan context.
2. Asterisk answers, starts `MixMonitor`, creates a call UUID, and connects
   the channel to AudioSocket at `127.0.0.1:9092`.
3. The AI bot receives caller audio, detects speech, transcribes it, queries
   the configured AI model, synthesizes speech with Piper, and sends audio back.
   If generation takes longer than one second, it plays a short filler in the
   detected or configured response language before sending the answer.
4. When the call ends, Asterisk closes the recording and creates a `.done`
   marker. The web transcription worker processes completed recordings.

For a browser-originated call to an ordinary extension, SIP.js establishes a
receive-only audio session. When it reaches the established state, the UI
sends a SIP REFER to `2000`; Asterisk permits transfers on endpoint `1003`.
Extensions `1999` and `2000` are excluded from automatic transfer so their
echo-test and direct-AI behavior remains available.

## SIP endpoints and dialplan

`config/pjsip.conf` defines:

- **1001** — UDP SIP endpoint for Linphone/softphones.
- **1002** — UDP SIP endpoint used as the agent/test destination.
- **1003** — WSS/WebRTC browser endpoint, with ICE, DTLS-SRTP, and transfer
  support enabled.

The repository contains the sample password `change-me-local` for these
extensions. Replace it before using the lab beyond a trusted network.

`config/extensions.conf` defines the `ai-lab` context:

- `1999`: answer, record, and run Asterisk `Echo()`.
- `1001`, `1002`, `1003`: record and dial the corresponding PJSIP endpoint.
- `2000`: answer, record, and attach to the local AI bot over AudioSocket.

The browser call UI validates destinations as digits, `*`, or `#`; actual
routing is still controlled by this dialplan. Configured extension routes are
not equivalent to external telephone-number routing.

## Dashboard, recording, and authentication

The dashboard is built from `web/src/main.js` and `web/src/style.css`, with
Vite and SIP.js. It includes:

- Dashboard login and a SIP.js WebRTC dialer.
- Direct calling, keypad/quick-dial controls, incoming-call controls, and
  automatic AI transfer for eligible answered calls.
- Recording playback/download, transcript display/search, and call history.
- A receive-only audio offer for calls that will be transferred to the bot;
  this avoids requiring microphone access for those outgoing handoff calls.
- An AI Models page for selecting and downloading Ollama, Whisper, and Piper
  models, or selecting a free-tier OpenRouter language model.
- An optional per-call AI context field on the phone desk, carried through
  Asterisk to the bot for the matching call.

`web/app.py` protects recording/transcript APIs with bearer-token sessions
(eight-hour lifetime) and limits repeated login attempts. It polls for WAV
files with completion markers and transcribes them locally with CPU
`faster-whisper`. The SQLite database and model data are stored in Docker
volumes.

The AI Models page uses authenticated APIs in `web/app.py`. LLM provider and
model choices, Whisper model, English/Hindi Piper voices, and independently
enabled English/Hindi AI response languages are stored in the shared SQLite
`model_settings` table. At least one response language must be enabled. Whisper
continues detecting caller language; with both response languages enabled, the
bot preserves its language-matching behavior, while a single enabled language
constrains both generated replies and voice selection. The bot reads these
settings for new speech turns; the web transcription worker reloads Whisper
when its selection changes. The page can start background downloads for
Ollama, Whisper, and Piper assets, which persist in their Docker volumes.
Download-job status is in-memory and is reset if the web container restarts.

OpenRouter's catalog is fetched on demand and filtered to models whose current
prompt and completion prices are both zero. Its API key is Fernet-encrypted in
SQLite with `MODEL_CONFIG_KEY`, generated in the ignored `data/model.env` by
`scripts/setup-web.sh` and shared with the bot. When OpenRouter is selected,
caller transcripts are sent to that external provider; use Ollama to keep
language-model processing local.

The phone desk assigns a UUID to each AI-directed outgoing call and sends it in
a custom INVITE header. If a context prompt is present, the authenticated web
API stores it under that UUID for at most five minutes; the prompt text itself
stays off SIP signaling. The dialplan inherits the UUID across a handoff and
uses it as the AudioSocket and AI-recording UUID. The bot consumes a matching
context prompt from shared SQLite once and adds it to the system message.
Expired or unused prompts are deleted by the web worker. With OpenRouter
selected, this context is also included in the external model request.

For debugging, the bot stores each model request's full message list and
response in `ai_call_turns`, keyed to the AI recording's UUID filename. The
bot marks a call active and stores each prompt before sending it to the model,
then updates the turn with the response or error. The authenticated recording
detail API lets both the live Phone Desk panel and call-history view poll these
turns. Prompts can contain transcripts and call context; they remain in the
local shared SQLite database, while OpenRouter requests are also sent to its
service when that provider is selected.

An editable persistent default is stored as `default_call_context` in
`model_settings` and exposed under AI Models. It pre-fills each new phone-desk
call. One-call edits do not change the default; clearing and saving the default
disables prefill. The built-in default asks for the caller's name and a short,
friendly story of 200 words or fewer. Existing databases still using the
previous built-in default are migrated at startup; custom defaults are kept.

## Ports and network exposure

| Port | Protocol | Purpose |
| --- | --- | --- |
| 5060 | UDP | SIP for Linphone/softphones |
| 8089 | TCP/TLS (WSS) | Browser SIP signaling at `/ws` |
| 10000–10100 | UDP | Asterisk RTP media |
| 8443 | TCP/TLS | HTTPS dashboard |
| 9092 | TCP | AudioSocket; published only on host loopback |
| 8088 | TCP/TLS | Asterisk HTTP service, bound to loopback |

The README contains matching `firewalld` commands for the LAN-facing ports.
Do not expose `9092`.

## Setup and operation

From the repository root:

```sh
./scripts/setup-web.sh
docker compose up -d --build
```

`scripts/setup-web.sh` generates a self-signed TLS certificate for the host's
LAN IPv4 address and random dashboard credentials under the ignored `data/`
directory. The browser device must trust `data/certs/asterisk.crt` for the
dashboard and WSS connection. Dashboard credentials are in `data/web.env`;
keep that file and the certificate private and do not copy their values into
documentation or chat.

Open `https://<host-LAN-IP>:8443`, sign in with the locally stored dashboard
credentials, and connect extension `1003`. Browser direct-AI calls, echo
tests, and answered inbound calls need an available microphone; ordinary
outgoing calls that automatically hand off to the bot do not.

Useful operations:

```sh
docker compose ps
docker compose logs --tail=100 asterisk ai-bot web-ui
docker exec asterisk-ai-lab asterisk -rx 'pjsip show contacts'
docker exec asterisk-ai-lab asterisk -rx 'dialplan show ai-lab'
```

After editing mounted Asterisk config, reload the relevant module or dialplan
from the Asterisk CLI (for example `pjsip reload`). Rebuild/recreate the
dashboard after frontend or backend changes with `docker compose up -d --build
web-ui`.

## Security and operational cautions

- This is a lab configuration. SIP endpoint passwords are sample credentials;
  change them before exposing the PBX beyond a trusted LAN.
- Dashboard credentials and the private key are generated under `data/` and
  are git-ignored. Do not commit them.
- `data/model.env` contains the encryption key for the saved OpenRouter API
  key. Keep it private and backed up with the SQLite database; losing it
  prevents decryption of that key.
- Selecting OpenRouter sends caller transcripts to an external service.
  Review its current terms and privacy practices before enabling it.
- The HTTPS certificate is self-signed and must be trusted on the browser
  device. A certificate warning can prevent secure browser media/WSS APIs.
- AudioSocket is loopback-only; do not publish it on a public/LAN interface.
- No SIP trunk, public phone-number routing, production authentication,
  high-availability, or production-grade secrets management is configured.

## Verification status

Previously validated in this working session:

- Docker Compose configuration and the dashboard's Vite production build.
- Dashboard HTTPS response and authentication behavior (unauthenticated
  recordings API returns `401`).
- The Asterisk WSS endpoint and synthetic recording/transcription/playback
  flows.
- Asterisk reports endpoint `1001` registered when Linphone is connected.

The receive-only browser handoff implementation has been built and deployed,
but a complete live browser call through `1001` and SIP REFER transfer to the
AI bot has not yet been confirmed end to end. Verify it with a trusted browser
certificate and an available, answering extension `1001` or `1002`.

The AI model-management implementation adds encrypted OpenRouter key storage,
free-model catalog lookup, local model downloads, and dashboard controls.
Build and API validation should be run after changes; live OpenRouter requests,
model downloads/switches, and call behavior with those switched models require
separate verification.

## Repository map

- `README.md` — Setup, certificate trust, dialing, and firewall instructions.
- `docker-compose.yml` — Service definitions, ports, and persistent volumes.
- `config/` — Asterisk PJSIP, HTTP/TLS, RTP, modules, and dialplan config.
- `ai_bot/` — AudioSocket protocol helper and local voice-bot service.
- `web/` — FastAPI API/transcription worker and Vite/SIP.js frontend.
- `scripts/setup-web.sh` — Local TLS certificate and dashboard credential
  generation.
- `data/` — Runtime secrets/certificates and is excluded by `.gitignore`.

## Project history

The initial investigation found Asterisk listening on UDP `5060` and returning
the expected SIP `401 Unauthorized` authentication challenge; the first issue
was connectivity/configuration rather than a stopped PBX. The README was
updated with firewalld rules. The project then gained a local CPU AI bot,
call recording/transcription, and a browser WebRTC dashboard. Recent work
added automatic handoff from answered browser-originated extension calls to
the bot and made those handoff calls receive-only so they can work without a
browser microphone. Current work adds dashboard controls for local and free
external model selection and downloads.

Worktree changes for this project have not been committed.
