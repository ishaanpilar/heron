#!/bin/bash
# Make a TLS certificate for the hub with mkcert, for:
#   <LocalHostName>.local, localhost, 127.0.0.1, ::1 and this Mac's current LAN IP.
# Output: certs/cert.pem, certs/key.pem (gitignored).
#
# This script does NOT run `mkcert -install` (that changes the Mac's trust store); do it
# yourself if you also want Mac browsers to trust the cert. The iPhone needs the root CA
# installed by hand: the steps are printed at the end.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v mkcert >/dev/null 2>&1; then
  cat >&2 <<'MSG'
mkcert is not installed. Install it yourself, then re-run this script:
    brew install mkcert
(Optional, for Mac browsers: mkcert -install. Not needed for the iPhone.)
MSG
  exit 1
fi

HOST="$(scutil --get LocalHostName).local"
IP=""
for ifc in en0 en1 en2; do
  IP="$(ipconfig getifaddr "$ifc" 2>/dev/null || true)"
  [ -n "$IP" ] && break
done

NAMES=("$HOST" localhost 127.0.0.1 ::1)
[ -n "$IP" ] && NAMES+=("$IP")

mkdir -p certs
mkcert -cert-file certs/cert.pem -key-file certs/key.pem "${NAMES[@]}"
chmod 600 certs/key.pem

CAROOT="$(mkcert -CAROOT)"
cat <<MSG

Certificate written to certs/cert.pem + certs/key.pem for: ${NAMES[*]}
(If the LAN IP changes, use https://$HOST:8443 or re-run this script.)

Trust it on the iPhone (once per mkcert CA):
  1. AirDrop "$CAROOT/rootCA.pem" to the iPhone
     (open "$CAROOT" in Finder:  open "$CAROOT").
     NEVER share rootCA-key.pem: it is the CA's private key.
  2. On the iPhone: Settings > Profile Downloaded > Install (enter passcode).
  3. Settings > General > About > Certificate Trust Settings >
     turn ON full trust for "mkcert ...".
  4. Start the hub (scripts/run_hub.sh) and open in Safari:
       https://$HOST:8443/?token=<HUB_TOKEN>
     then Share > Add to Home Screen.
MSG
