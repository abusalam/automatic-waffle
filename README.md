# Local Asterisk SIP-to-AI Lab

This setup is for local LAN testing only. The SIP credentials are not secure
for production use.

## Start

```sh
cd sip-ai-lab
docker compose up -d
```

## Linphone

- Username: `1001`
- Password: `change-me-local`
- Domain: the host's primary LAN IP (for example, `192.168.1.10`)
- Transport: `UDP`
- Codec: `PCMU/ulaw`

Use `1999` for a two-way echo test, `1002` for the simulated agent target,
and `2000` for the AI bridge hook (currently falls back to echo).
