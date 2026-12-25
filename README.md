# Local Asterisk SIP-to-AI Lab

This setup is for local LAN testing only. The SIP credentials are not secure
for production use.

## Start

```sh
cd sip-ai-lab
./scripts/setup-web.sh
docker compose up -d --build
```

On first start, the AI service downloads its local speech and language models.
The setup script creates a LAN TLS certificate and a random dashboard password
under the ignored `data/` directory. To use a different host address, pass it
to the script, for example `./scripts/setup-web.sh 192.168.1.10`.

```sh
cat data/web.env
```

Trust `data/certs/asterisk.crt` on the device that will run the browser phone.
On AlmaLinux/Fedora, install it in the system trust store:

```sh
sudo cp data/certs/asterisk.crt /etc/pki/ca-trust/source/anchors/asterisk-ai-lab.crt
sudo update-ca-trust
```

Then open `https://<host-LAN-IP>:8443`, sign in with the credentials in
`data/web.env`, and connect SIP extension `1003` with password
`change-me-local`. The browser needs the trusted certificate for both the
dashboard and WebRTC connection.

The page places calls directly from the browser to configured PBX extensions.
Calls to extensions other than `1999` (echo test) and `2000` (AI assistant)
are automatically transferred to the AI assistant when the called extension
answers. These receive-only handoff calls do not require a browser microphone.
Direct calls to `2000`, the `1999` echo test, and answering calls in the browser
do require microphone access. Completed calls are recorded locally; recordings
and English/Hindi transcripts appear in the call history after the call ends.
AI call recordings also show the exact prompts sent to the model and its
responses, turn by turn, for debugging. The Phone Desk also updates a live
interaction panel while an AI call is in progress. These logs are stored
locally and protected by dashboard sign-in; they can include caller speech and
call context.
External phone numbers require configuring a SIP trunk and outbound dialplan
first.

Before placing a call from the phone desk, you can add optional context for
the AI assistant. It is attached to that call only and consumed once by the
bot; unused context expires after five minutes. The prompt is kept off SIP
signaling. If OpenRouter is selected, the context is sent to that provider
along with caller transcripts.

The phone desk pre-fills this field from **AI models → Default AI context**.
Edit that saved default or clear it there; changes made only in the phone desk
apply to one call and do not overwrite the default. The built-in default asks
the assistant to ask the caller's name, then tell a short, friendly story in
200 words or fewer.

## AI model settings

After running `./scripts/setup-web.sh` and starting the stack, open **AI
models** in the dashboard to choose an installed Ollama model, a Whisper
transcription model, and English/Hindi Piper voices. The page can download
Ollama, Whisper, and Piper models; downloads require internet access from the
relevant containers. Model files persist in Docker volumes. Whisper changes
also apply to dashboard recording transcription.
Enable English, Hindi, or both as AI response languages on this page. Whisper
continues to detect the caller's language; if only one response language is
enabled, the assistant uses that language and its matching voice.

If an AI response takes longer than one second, the bot plays a brief
language-matched spoken filler before the response.

The alternative OpenRouter provider lists models whose current prompt and
completion prices are both zero. Add an API key in the dashboard to enable it.
The key is encrypted in the local SQLite database using a generated key in
`data/model.env`; keep that file private and backed up alongside the local
database. If the encryption key is lost, a saved OpenRouter key cannot be
decrypted.

When OpenRouter is selected, caller speech transcripts are sent to OpenRouter
to generate responses. Review its current privacy and model terms before use;
keep Ollama selected for local-only language-model processing. Free model
availability and pricing can change. Download progress is held in memory, so
restarting the web container resets the displayed jobs, but completed model
files remain in their volumes.

For SIP clients such as Linphone, the existing `1001` account remains
available over UDP on port `5060`.

## Firewall (firewalld)

Allow the browser dashboard, WebRTC signaling, SIP clients, and RTP media:

```sh
sudo firewall-cmd --permanent --add-port=8443/tcp
sudo firewall-cmd --permanent --add-port=8089/tcp
sudo firewall-cmd --permanent --add-port=5060/udp
sudo firewall-cmd --permanent --add-port=10000-10100/udp
sudo firewall-cmd --reload
```

Port `9092` for the AI bot is loopback-only and does not need a firewall rule.
Dashboard login protects recording and transcript access; keep the generated
certificate and `data/web.env` private, and change the sample SIP credentials
before exposing the lab beyond a trusted LAN.
