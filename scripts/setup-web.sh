#!/bin/sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
LAN_IP=${1:-$(ip -4 route get 1.1.1.1 | awk '{for (i = 1; i <= NF; i++) if ($i == "src") {print $(i + 1); exit}}')}

python3 - "$LAN_IP" <<'PY'
import ipaddress
import sys

try:
    ipaddress.ip_address(sys.argv[1])
except ValueError as error:
    raise SystemExit(f"Pass the LAN IPv4 address for this host: {error}")
PY

CERT_DIR="$ROOT/data/certs"
mkdir -p "$CERT_DIR"
chmod 700 "$ROOT/data" "$CERT_DIR"
if [ ! -f "$CERT_DIR/asterisk.crt" ] || [ ! -f "$CERT_DIR/asterisk.key" ]; then
    openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 \
        -keyout "$CERT_DIR/asterisk.key" \
        -out "$CERT_DIR/asterisk.crt" \
        -subj "/CN=$LAN_IP" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1,IP:$LAN_IP" \
        -addext "basicConstraints=critical,CA:TRUE"
    chmod 600 "$CERT_DIR/asterisk.key"
fi

if [ ! -f "$ROOT/data/web.env" ]; then
    printf 'DASHBOARD_USERNAME=admin\nDASHBOARD_PASSWORD=%s\n' "$(openssl rand -hex 24)" > "$ROOT/data/web.env"
    chmod 600 "$ROOT/data/web.env"
fi

if [ ! -f "$ROOT/data/model.env" ] || ! grep -qE '^MODEL_CONFIG_KEY=.{44}$' "$ROOT/data/model.env"; then
    MODEL_CONFIG_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
    if [ "${#MODEL_CONFIG_KEY}" -ne 44 ]; then
        printf 'Could not generate the model encryption key.\n' >&2
        exit 1
    fi
    printf 'MODEL_CONFIG_KEY=%s\n' "$MODEL_CONFIG_KEY" > "$ROOT/data/model.env"
    chmod 600 "$ROOT/data/model.env"
fi

printf 'Created local TLS certificate for %s and dashboard credentials.\n' "$LAN_IP"
printf 'Dashboard login: admin (password is saved in %s/data/web.env)\n' "$ROOT"
printf 'Trust %s on your browser device, then open https://%s:8443\n' "$CERT_DIR/asterisk.crt" "$LAN_IP"
