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
External phone numbers require configuring a SIP trunk and outbound dialplan
first.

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
